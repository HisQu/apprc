"""Composable Typer runtime for AppRC config command integration."""

from __future__ import annotations

# == Standard Library ========================
import inspect
import sys
from os import environ
from collections.abc import Callable, Collection, Iterator, Mapping, Sequence
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field, replace
from pathlib import Path
from types import MappingProxyType
from typing import TYPE_CHECKING, Any, Generic, Literal, TypeVar, cast

# == 3rd Party ===============================
import typer
from typer.core import TyperGroup

from apprc.definition.installation import (
    InstallationError,
    NativeAppdataConflict,
)
from apprc.definition.resolution import ResolveOptions
from apprc.definition.maintenance import MaintenanceHandlers
from apprc.interfaces.cli._typer_utils import (
    args_after_cli_command,
    parse_leading_options,
    help_requested_before_separator,
    run_typer_app,
    structural_help_requested,
)
from apprc.interfaces.cli.context import (
    APPRC_CONTEXT_META_KEY,
    CliRuntimeContext,
    CliRuntimeOptions,
    CliRuntimeOptionsProtocol,
    InstallationCommandContext,
    installation_command_context_from,
    prepare_cli_runtime_context,
    prepare_installation_command_context,
    prepare_native_installation_context,
)
from apprc.interfaces.cli.config_command.state import (
    DEFAULT_CONFIG_RUNTIME_INDEPENDENT_ACTIONS,
    ConfigRuntimePolicy,
    DefaultConfigCliState,
)
from apprc.interfaces.cli.options import (
    COMMON_CLI_FLAG_OPTIONS,
    COMMON_CLI_VALUE_OPTIONS,
)
from apprc.public.app_rc import AppRC
from apprc.runtime.logging import ResolutionLogger


if TYPE_CHECKING:
    from apprc.distribution.models import NativeBinding
    from apprc.interfaces.cli.config_command import ConfigSelectorContext
    from apprc.interfaces.tui import ConfigEditorApp
    from apprc.interfaces.tui.launcher.model import (
        LauncherHandler,
        LauncherSpec,
    )

OptionsT = TypeVar("OptionsT", bound=CliRuntimeOptionsProtocol)
StateT = TypeVar("StateT")

type CliArgvProvider = Callable[[], Sequence[str]]

type MountCliRuntimeStateFactory[StateT] = Callable[
    [CliRuntimeContext[Any]],
    StateT,
]
type CliRuntimeStateFactory[OptionsT: CliRuntimeOptionsProtocol, StateT] = (
    Callable[
        [CliRuntimeContext[OptionsT], OptionsT],
        StateT,
    ]
)

_HELP_OPTIONS = frozenset(("--help", "-h"))


@dataclass(frozen=True, slots=True)
class _Invocation:
    installation_command: bool = False
    skip_runtime_setup: bool = False
    help_requested: bool = False
    doctor: bool = False


@dataclass(slots=True)
class CliRuntimeSession(Generic[StateT]):
    """Prepared AppRC CLI context plus app-owned runtime state.

    :param apprc_context: AppRC resolution context, absent for authoring commands.
    :param state: Application runtime state, or ``None`` when resolution was
        intentionally skipped.
    """

    apprc_context: CliRuntimeContext[Any] | InstallationCommandContext | None
    state: StateT | None = None

    @property
    def runtime_setup_skipped(self) -> bool:
        """Return whether app runtime state was intentionally not built."""
        return (
            self.apprc_context is None
            or self.apprc_context.runtime_setup_skipped
        )


@dataclass(frozen=True, slots=True)
class RuntimeIndependentCommand:
    """Declare CLI command actions that can run without app runtime state.

    :param exact_actions: Complete action-token sequences that do not need
        runtime state.
    :param action_prefixes: Action-token prefixes whose whole subtrees do not
        need runtime state.
    :param skip_empty: Whether a bare command group may skip runtime state.
    :param skip_help: Whether help for this command group or its declared
        actions may skip runtime state when evaluating the policy directly.
        Mounted runtimes handle recognized nested help before policy evaluation.
    """

    exact_actions: Collection[tuple[str, ...]] = ()
    action_prefixes: Collection[tuple[str, ...]] = ()
    skip_empty: bool = False
    skip_help: bool = True

    def __post_init__(self) -> None:
        """Normalize action declarations for stable matching."""
        exact_actions = _normalize_action_paths(
            self.exact_actions,
            field_name="exact_actions",
        )
        action_prefixes = _normalize_action_paths(
            self.action_prefixes,
            field_name="action_prefixes",
        )
        object.__setattr__(self, "exact_actions", exact_actions)
        object.__setattr__(
            self,
            "action_prefixes",
            action_prefixes,
        )

    def matches(
        self,
        args: Sequence[str],
        *,
        flag_options: Collection[str],
        value_options: Collection[str],
    ) -> bool:
        """Return whether child tokens match this runtime-independent command.

        :param args: Tokens after the CLI command group.
        :param flag_options: Options that consume no values.
        :param value_options: Options that consume one following value.
        :return: Whether app runtime setup may be skipped.
        """
        parsed = parse_leading_options(
            args,
            flag_options=flag_options,
            value_options=value_options,
        )
        if parsed.separator_before_action:
            return False
        return self.matches_action_tokens(parsed.action_tokens)

    def matches_action_tokens(self, action_tokens: Sequence[str]) -> bool:
        """Return whether already-stripped action tokens may skip runtime.

        :param action_tokens: Tokens beginning with the child action or help
            option.
        :return: Whether app runtime setup may be skipped.
        """
        if "--" in action_tokens:
            return False
        if not action_tokens:
            return self.skip_empty
        if _is_help_request(action_tokens):
            return self.skip_help
        if self._matches_declared_action_help(action_tokens):
            return self.skip_help
        if _matches_any_exact(action_tokens, self.exact_actions):
            return True
        return _matches_any_prefix(action_tokens, self.action_prefixes)

    def _matches_declared_action_help(
        self,
        action_tokens: Sequence[str],
    ) -> bool:
        """Return whether tokens are help for one declared action path."""
        for action in self.exact_actions:
            action_length = len(action)
            if tuple(
                action_tokens[:action_length]
            ) == action and _is_help_request(action_tokens[action_length:]):
                return True
        for prefix in self.action_prefixes:
            prefix_length = len(prefix)
            if tuple(
                action_tokens[:prefix_length]
            ) == prefix and structural_help_requested(
                action_tokens[prefix_length:]
            ):
                return True
        return False


@dataclass(frozen=True, slots=True)
class CliRuntimePolicy:
    """Skip runtime setup for config and declared CLI command paths.

    :param runtime_independent_commands: CLI command declarations keyed by command
        name.
    :param config_runtime_independent_actions: Generated config actions that can run
        without full runtime state.
    :param config_skip_invalid_options: Whether unknown leading generated
        config options should skip runtime setup so Typer can report the
        parse error directly.
    :param extra_cli_flag_options: App-specific CLI options that consume no
        values.
    :param extra_cli_value_options: App-specific CLI options that consume one
        value.
    """

    runtime_independent_commands: Mapping[str, RuntimeIndependentCommand] = (
        field(default_factory=dict)
    )
    config_runtime_independent_actions: Collection[str] = (
        DEFAULT_CONFIG_RUNTIME_INDEPENDENT_ACTIONS
    )
    config_skip_invalid_options: bool = True
    extra_cli_flag_options: Collection[str] = ()
    extra_cli_value_options: Collection[str] = ()

    def __post_init__(self) -> None:
        """Normalize action and option declarations."""
        object.__setattr__(
            self,
            "runtime_independent_commands",
            MappingProxyType(dict(self.runtime_independent_commands)),
        )
        object.__setattr__(
            self,
            "config_runtime_independent_actions",
            frozenset(self.config_runtime_independent_actions),
        )
        object.__setattr__(
            self,
            "extra_cli_flag_options",
            frozenset(self.extra_cli_flag_options),
        )
        object.__setattr__(
            self,
            "extra_cli_value_options",
            frozenset(self.extra_cli_value_options),
        )

    @property
    def cli_flag_options(self) -> Collection[str]:
        """Return AppRC standard flag options plus app-specific additions."""
        return COMMON_CLI_FLAG_OPTIONS | frozenset(self.extra_cli_flag_options)

    @property
    def cli_value_options(self) -> Collection[str]:
        """Return AppRC standard value options plus app-specific additions."""
        return COMMON_CLI_VALUE_OPTIONS | frozenset(
            self.extra_cli_value_options
        )

    def request_skips_runtime(
        self,
        ctx: typer.Context,
        *,
        tokens: Sequence[str],
        config_group_name: str,
        maintenance_group_name: str = "app",
    ) -> bool:
        """Return whether one CLI run can avoid runtime state.

        :param ctx: Active Typer context from the app callback.
        :param tokens: Command tokens without the executable name.
        :param config_group_name: Generated config command group name.
        :param maintenance_group_name: Configured maintenance group name.
        :return: Whether app runtime state can be skipped.
        """
        command_name = ctx.invoked_subcommand
        if command_name is None:
            return False
        if command_name == config_group_name:
            return self._config_policy(
                config_group_name,
            ).request_skips_runtime(tokens=tokens)
        args = args_after_cli_command(
            command_name,
            tokens=tokens,
            cli_value_options=self.cli_value_options,
        )
        if args is None:
            return False
        if command_name == maintenance_group_name:
            return not parse_leading_options(
                args,
                flag_options=self.cli_flag_options,
                value_options=self.cli_value_options,
            ).separator_before_action
        declaration = self.runtime_independent_commands.get(command_name)
        if help_requested_before_separator(
            args, value_options=self.cli_value_options
        ):
            return declaration is None or declaration.skip_help
        return self._declared_actions_skip_runtime(args, declaration)

    def _declared_actions_skip_runtime(
        self,
        args: Sequence[str],
        declaration: RuntimeIndependentCommand | None,
    ) -> bool:
        """Match child action tokens after help has been handled."""
        if declaration is None:
            return False
        parsed = parse_leading_options(
            args,
            flag_options=self.cli_flag_options,
            value_options=self.cli_value_options,
        )
        return (
            not parsed.separator_before_action
            and declaration.matches_action_tokens(parsed.action_tokens)
        )

    def _config_policy(self, config_group_name: str) -> ConfigRuntimePolicy:
        """Return a config policy aligned with this CLI command shape."""
        return ConfigRuntimePolicy(
            config_group_name=config_group_name,
            root_flag_options=self.cli_flag_options,
            root_value_options=self.cli_value_options,
            runtime_independent_actions=(
                self.config_runtime_independent_actions
            ),
            skip_invalid_options=self.config_skip_invalid_options,
        )


@dataclass(frozen=True, slots=True)
class CliRuntime(Generic[OptionsT, StateT]):
    """Compose AppRC config CLI behavior into an app-owned Typer callback.

    :param apprc: Application config facade.
    :param state_type: Runtime state type expected on ``ctx.obj``.
    :param state_factory: Factory that builds app state after AppRC resolution.
    :param config_group_name: Name used for the generated config command group.
    :param runtime_policy: Optional runtime skip policy.
    :param workspace_required: Runtime workspace policy, independent of declaration.
    :param args_provider: Optional command-token provider for tests/forwarders.
    :param runtime_payload: Optional serializer for generated ``config show``.
    :param active_workspace_root_with_context: Optional selector-aware resolver.
    :param initial_workspace_with_context: Optional selector-aware editor resolver.
    :param editor_app_cls: Optional Textual config editor subclass.
    :param runtime_error_param_hint: Parameter hint for runtime-payload errors.
    :param setup_logging: Optional application logging setup callable.
    :param logger: Optional application logger for resolution status.
    :param maintenance_group_name: Public name for the maintenance subtree.
    """

    apprc: AppRC
    state_type: type[StateT] = field(
        default=cast(type[StateT], DefaultConfigCliState)
    )
    state_factory: CliRuntimeStateFactory[OptionsT, StateT] | None = None
    config_group_name: str = "config"
    runtime_policy: ConfigRuntimePolicy | CliRuntimePolicy | None = None
    workspace_required: bool = False
    args_provider: CliArgvProvider | None = None
    runtime_payload: Callable[[StateT], Mapping[str, Any]] | None = None
    active_workspace_root_with_context: (
        Callable[[StateT, "ConfigSelectorContext"], Path | None] | None
    ) = None
    initial_workspace_with_context: (
        Callable[[StateT, "ConfigSelectorContext"], str | None] | None
    ) = None
    editor_app_cls: type["ConfigEditorApp"] | None = None
    help: str | None = None
    setup_message: str | None = None
    runtime_error_param_hint: str = "CONFIG"
    setup_logging: Callable[..., Any] | None = None
    logger: ResolutionLogger | None = None
    maintenance_group_name: str = field(default="app", kw_only=True)
    native_binding: NativeBinding | None = field(default=None, kw_only=True)
    _forwarded_args: ContextVar[tuple[str, ...] | None] = field(
        default_factory=lambda: ContextVar(
            "apprc_cli_runtime_forwarded_args",
            default=None,
        ),
        init=False,
        repr=False,
        compare=False,
    )
    _launcher_callbacks: set[Callable[..., object]] = field(
        default_factory=set,
        init=False,
        repr=False,
        compare=False,
    )

    def __post_init__(self) -> None:
        """Validate custom state and direct config policy names."""
        if self.workspace_required and not self.apprc.schema.uses_workspaces():
            raise ValueError(
                "workspace_required=True requires Workspaces to be declared."
            )
        if (
            self.state_factory is None
            and self.state_type is not DefaultConfigCliState
        ):
            raise TypeError(
                "CliRuntime requires state_factory when state_type is "
                "custom. Pass state_factory=... or omit state_type to use "
                "DefaultConfigCliState."
            )
        if (
            isinstance(self.runtime_policy, ConfigRuntimePolicy)
            and self.runtime_policy.config_group_name != self.config_group_name
        ):
            raise ValueError(
                "CliRuntime config_group_name must match "
                "runtime_policy.config_group_name."
            )

    def _installation_context(
        self,
        ctx: typer.Context,
        options: OptionsT,
        *,
        path_error: str | NativeAppdataConflict | None = None,
    ) -> InstallationCommandContext:
        """Select host recovery context or declaration-only native recovery."""
        if self.native_binding is None:
            return prepare_installation_command_context(
                ctx, self.apprc, options, path_error=path_error
            )
        context = prepare_native_installation_context(
            ctx,
            self.native_binding,
            options,
            environment=environ,
        )
        if path_error is not None:
            context = replace(context, path_error=path_error)
            ctx.meta[APPRC_CONTEXT_META_KEY] = context
        return context

    def prepare(
        self,
        ctx: typer.Context,
        options: OptionsT,
    ) -> CliRuntimeSession[StateT]:
        """Prepare AppRC metadata and app runtime state for one CLI run.

        :param ctx: Active Typer context from the app callback.
        :param options: CLI option object carrying AppRC-compatible fields.
        :return: Prepared session metadata and optional app state.
        """
        if ctx.invoked_subcommand == "dist" and isinstance(
            ctx.command, TyperGroup
        ):
            from apprc.interfaces.cli._distribution_command import (
                distribution_group,
            )

            group = ctx.command.get_command(ctx, "dist")
            callback = group.callback if group is not None else None
            if (
                callback is not None
                and inspect.unwrap(callback) is distribution_group
            ):
                parsed = CliRuntimeOptions.from_options(options)
                ctx.meta["apprc.distribution.runtime_options"] = replace(
                    parsed,
                    env_files=tuple(
                        path.absolute() for path in parsed.env_files
                    ),
                )
                return CliRuntimeSession(apprc_context=None)
        if ctx.resilient_parsing:
            context = self._installation_context(ctx, options)
            return CliRuntimeSession(apprc_context=context)
        invocation = self._classify_invocation(ctx)
        if invocation.help_requested:
            return CliRuntimeSession(apprc_context=None)
        if invocation.installation_command:
            ctx.meta["apprc.update.maintenance_group"] = (
                self.maintenance_group_name
            )
            diagnostic_context = self._installation_context(ctx, options)
            return CliRuntimeSession(apprc_context=diagnostic_context)
        try:
            apprc_context = prepare_cli_runtime_context(
                ctx,
                self.apprc,
                options,
                skip_runtime_setup=invocation.skip_runtime_setup,
                workspace_required=self.workspace_required,
                setup_logging=self.setup_logging,
                logger=self.logger,
                installation_context=(
                    self._installation_context(ctx, options)
                    if self.native_binding is not None
                    else None
                ),
            )
        except (InstallationError, OSError, ValueError) as error:
            if not invocation.doctor:
                raise
            diagnostic_context = self._installation_context(
                ctx,
                options,
                path_error=error
                if isinstance(error, NativeAppdataConflict)
                else str(error),
            )
            return CliRuntimeSession(apprc_context=diagnostic_context)

        if apprc_context.runtime_setup_skipped:
            return CliRuntimeSession(apprc_context=apprc_context)

        state = self._build_state(apprc_context, options)
        if not isinstance(state, self.state_type):
            raise RuntimeError(
                "CliRuntime state_factory returned "
                f"{type(state).__name__}; expected {self.state_type.__name__}."
            )
        ctx.obj = state
        return CliRuntimeSession(apprc_context=apprc_context, state=state)

    def _build_state(
        self,
        apprc_context: CliRuntimeContext[OptionsT],
        options: OptionsT,
    ) -> StateT:
        """Build app-owned state after runtime resolution has completed."""
        if self.state_factory is not None:
            return self.state_factory(apprc_context, options)
        return cast(
            StateT,
            DefaultConfigCliState.from_context(apprc_context),
        )

    def mount_app_groups(
        self,
        app: typer.Typer,
        *,
        handlers: MaintenanceHandlers = MaintenanceHandlers(),
        maintenance_help_panel: str = "AppRC: Commands",
        installation_management: bool = False,
        installer_entrypoint: Callable[[Sequence[str]], int] | None = None,
        host_diagnostics: Callable[[], Mapping[str, object]] | None = None,
        resource_diagnostics: Mapping[
            Literal["appdata", "cache", "state"],
            Callable[[Path], Mapping[str, object]],
        ]
        | None = None,
        resource_group_extensions: Mapping[
            Literal["appdata", "cache", "state"],
            Callable[[typer.Typer], None],
        ]
        | None = None,
        launcher_spec: LauncherSpec | None = None,
        launcher_handlers: Mapping[str, LauncherHandler] | None = None,
    ) -> dict[str, typer.Typer]:
        """Build groups off-tree, preflight every root name, then mount them."""
        from apprc.interfaces.cli.config_command.app import (
            build_config_typer_app,
        )
        from apprc.interfaces.cli.maintenance_command import (
            mount_maintenance_groups,
        )

        if not isinstance(app, typer.Typer):
            raise TypeError(
                "mount_app_groups supports typer.Typer instances only."
            )
        if installer_entrypoint is not None and not callable(
            installer_entrypoint
        ):
            raise TypeError("installer_entrypoint must be callable.")
        if launcher_handlers is not None and launcher_spec is None:
            raise ValueError("launcher_handlers requires launcher_spec.")

        from apprc.interfaces.cli._distribution_authoring import (
            discover_checkout_installation,
        )
        from apprc.interfaces.cli._distribution_command import (
            build_authoring_group,
        )

        staging = typer.Typer()
        authoring, editable_preview = (
            discover_checkout_installation(
                self.apprc.schema.command_name, self.apprc.schema.app_id
            )
            if self.native_binding is None
            else (None, False)
        )
        checkout_installer = (
            authoring
            if installer_entrypoint is None and installation_management
            else None
        )
        if checkout_installer is not None:

            def install_checkout(arguments: Sequence[str]) -> int:
                tokens = self.current_args()
                suffix = args_after_cli_command(
                    self.maintenance_group_name,
                    tokens=tokens,
                    cli_value_options=self.cli_value_options,
                )
                root_arguments = (
                    tokens[: len(tokens) - len(suffix) - 1]
                    if suffix is not None
                    else ()
                )
                return checkout_installer.install(
                    arguments, root_arguments=root_arguments
                )

            installer_entrypoint = install_checkout

        mounted = mount_maintenance_groups(
            staging,
            self.apprc,
            handlers=handlers,
            maintenance_help_panel=maintenance_help_panel,
            maintenance_group_name=self.maintenance_group_name,
            config_group_name=self.config_group_name,
            installation_management=installation_management,
            installer_entrypoint=installer_entrypoint,
            checkout_installation=checkout_installer is not None,
            editable_preview=installation_management and editable_preview,
            preview_options=checkout_installer is not None
            and checkout_installer.preview,
            native_management=self.native_binding is not None,
            host_diagnostics=host_diagnostics,
            resource_diagnostics=resource_diagnostics,
            resource_group_extensions=resource_group_extensions,
        )
        if installation_management:
            from apprc.interfaces.cli.installation_command import update_command

            mounted[self.maintenance_group_name].command(
                "update",
                rich_help_panel=maintenance_help_panel,
            )(update_command)
            if self.apprc.schema.update_alias:
                staging.command(
                    "update", rich_help_panel=maintenance_help_panel
                )(update_command)
        config_enabled = bool(
            self.apprc.schema.paths.config
            or self.apprc.schema.owners
            or self.apprc.schema.user_dotenv is not None
        )
        if config_enabled:
            config_app = build_config_typer_app(
                self.apprc,
                state_type=self.state_type,
                runtime_payload=self.runtime_payload,
                active_workspace_root_with_context=self.active_workspace_root_with_context,
                initial_workspace_with_context=self.initial_workspace_with_context,
                editor_app_cls=self.editor_app_cls,
                help=self.help,
                setup_message=self.setup_message,
                runtime_error_param_hint=self.runtime_error_param_hint,
                config_group_name=self.config_group_name,
                maintenance_group_name=self.maintenance_group_name,
            )
            staging.add_typer(
                config_app,
                name=self.config_group_name,
                rich_help_panel=maintenance_help_panel,
            )
            mounted[self.config_group_name] = config_app
        if launcher_spec is not None:
            self._mount_launcher(
                staging, launcher_spec, launcher_handlers or {}
            )

        if authoring is not None:
            dist_app = build_authoring_group(
                authoring,
                self.apprc,
                self.maintenance_group_name,
                installation_management=installation_management,
            )
            staging.add_typer(
                dist_app, name="dist", rich_help_panel=maintenance_help_panel
            )
            mounted["dist"] = dist_app

        entries = _registered_typer_names(staging)
        _ensure_unique_names(entries)
        collisions = set(entries) & set(_registered_typer_names(app))
        if collisions:
            raise RuntimeError(
                "AppRC cannot mount because these command names are already "
                "in use: " + ", ".join(sorted(collisions))
            )

        app.registered_groups.extend(staging.registered_groups)
        app.registered_commands.extend(staging.registered_commands)
        return mounted

    def _classify_invocation(self, ctx: typer.Context) -> _Invocation:
        """Classify runtime needs using one capture of the invocation tokens."""
        tokens = tuple(self.current_args())
        value_options = self.cli_value_options
        if self._is_mounted_installation_command(ctx):
            return _Invocation(
                installation_command=True,
                help_requested=help_requested_before_separator(
                    tokens, value_options=value_options
                ),
            )
        command_name = ctx.invoked_subcommand
        args = (
            args_after_cli_command(
                command_name, tokens=tokens, cli_value_options=value_options
            )
            if command_name is not None
            else None
        )
        maintenance_group = self.maintenance_group_name
        is_maintenance = command_name == maintenance_group
        if is_maintenance:
            maintenance_args = args
        elif (
            args is None
            or maintenance_group.startswith("-")
            or (command_name is not None and command_name.startswith("-"))
        ):
            # > Forwarded tokens can name a different command than Typer.
            # > The parser also accepts command names that look like options.
            maintenance_args = args_after_cli_command(
                maintenance_group,
                tokens=tokens,
                cli_value_options=value_options,
            )
        else:
            maintenance_args = None
        maintenance_action = None
        if maintenance_args is not None:
            parsed = parse_leading_options(
                maintenance_args,
                flag_options=self.cli_flag_options,
                value_options=value_options,
            )
            if not parsed.separator_before_action and parsed.action_tokens:
                maintenance_action = parsed.action_tokens[0]
        installation_command = maintenance_action in {
            "install",
            "recover-runtime",
            "uninstall",
            "migrate",
            "update",
        }
        skip_runtime_setup = not installation_command and (
            is_maintenance
            or (
                command_name == "workspace"
                and self.apprc.schema.workspaces is not None
            )
            or (
                args is not None
                and help_requested_before_separator(
                    args, value_options=value_options
                )
            )
            or self._policy_skips_runtime(ctx, tokens, args)
        )
        return _Invocation(
            installation_command=installation_command,
            skip_runtime_setup=skip_runtime_setup,
            help_requested=(installation_command or skip_runtime_setup)
            and help_requested_before_separator(
                tokens, value_options=value_options
            ),
            doctor=is_maintenance and maintenance_action in {"doctor", "paths"},
        )

    def _policy_skips_runtime(
        self,
        ctx: typer.Context,
        tokens: Sequence[str],
        args: Sequence[str] | None,
    ) -> bool:
        configured_policy = self.runtime_policy
        policy = configured_policy or CliRuntimePolicy()
        command_name = ctx.invoked_subcommand
        if type(policy) is CliRuntimePolicy and (
            configured_policy is None or policy is configured_policy
        ):
            if command_name is None or args is None:
                return False
            if command_name == self.config_group_name:
                config_policy = policy._config_policy(self.config_group_name)
                return config_policy._actions_skip_runtime(args)
            return policy._declared_actions_skip_runtime(
                args, policy.runtime_independent_commands.get(command_name)
            )
        if isinstance(policy, CliRuntimePolicy):
            return policy.request_skips_runtime(
                ctx,
                tokens=tokens,
                config_group_name=self.config_group_name,
                maintenance_group_name=self.maintenance_group_name,
            )
        if (
            type(policy) is ConfigRuntimePolicy
            and command_name == self.config_group_name
            and args is not None
        ):
            return policy._actions_skip_runtime(args)
        return policy.request_skips_runtime(tokens=tokens)

    @property
    def cli_flag_options(self) -> Collection[str]:
        policy = self.runtime_policy
        if isinstance(policy, CliRuntimePolicy):
            return policy.cli_flag_options
        if isinstance(policy, ConfigRuntimePolicy):
            return policy.root_flag_options
        return COMMON_CLI_FLAG_OPTIONS

    @property
    def cli_value_options(self) -> Collection[str]:
        policy = self.runtime_policy
        if isinstance(policy, CliRuntimePolicy):
            return policy.cli_value_options
        if isinstance(policy, ConfigRuntimePolicy):
            return policy.root_value_options
        return COMMON_CLI_VALUE_OPTIONS

    def current_args(self) -> Sequence[str]:
        """Return the command tokens this runtime should inspect.

        :return: Forwarded tokens during ``run_forwarded(...)`` or the app's
            normal argument provider otherwise.
        """
        forwarded_args = self._forwarded_args.get()
        if forwarded_args is not None:
            return forwarded_args
        if self.args_provider is not None:
            return self.args_provider()
        return sys.argv[1:]

    def _is_mounted_installation_command(self, ctx: typer.Context) -> bool:
        """Recognize AppRC's own root update and launch callbacks."""
        name = ctx.invoked_subcommand
        if name not in ("update", "launch") or not isinstance(
            ctx.command, TyperGroup
        ):
            return False
        command = ctx.command.get_command(ctx, name)
        if command is None or command.callback is None:
            return False
        callback = inspect.unwrap(command.callback)
        if name == "update":
            from apprc.interfaces.cli.installation_command import update_command

            return callback is update_command
        return callback in self._launcher_callbacks

    def _mount_launcher(
        self,
        app: typer.Typer,
        spec: LauncherSpec,
        handlers: Mapping[str, LauncherHandler],
    ) -> None:
        """Register a root command that opens the existing Textual launcher."""

        @app.command(
            "launch",
            help="Open the interactive AppRC application launcher.",
            short_help="Open the interactive AppRC application launcher.",
            rich_help_panel="AppRC: Commands",
        )
        def launch(ctx: typer.Context) -> None:
            from apprc.interfaces.tui.launcher.model import run_launcher

            context = installation_command_context_from(ctx)
            if context is None:
                raise RuntimeError(
                    "AppRC launcher requires captured recovery context."
                )
            options = context.runtime_options
            resolve_options = ResolveOptions(
                env_files=options.env_files,
                env_file_overrides_os_environ=options.env_file_overrides_os_environ,
                load_dotenv_layers=options.load_dotenv_layers,
                workspace=options.workspace,
                layout=options.layout,
            )
            run_launcher(
                self.apprc,
                spec=spec,
                options=resolve_options,
                environment=context.environment,
                handlers=handlers,
                log_level=options.log_level,
            )

        self._launcher_callbacks.add(launch)

    @contextmanager
    def forwarded_args(self, args: Sequence[str]) -> Iterator[None]:
        """Temporarily make this runtime inspect forwarded child tokens.

        :param args: Child app arguments without a program name.
        :return: Context manager that restores the previous argument source.
        """
        token = self._forwarded_args.set(tuple(args))
        try:
            yield
        finally:
            self._forwarded_args.reset(token)

    def run_forwarded(
        self,
        target_app: typer.Typer,
        *,
        args: Sequence[str],
        prog_name: str,
    ) -> None:
        """Run a nested Typer app while preserving AppRC runtime inspection.

        :param target_app: Typer app to execute in this process.
        :param args: Child app arguments without a program name.
        :param prog_name: Display program name for help and errors.
        """
        forwarded_args = tuple(args)
        with self.forwarded_args(forwarded_args):
            run_typer_app(
                target_app,
                args=list(forwarded_args),
                prog_name=prog_name,
            )


def ensure_config_group_name_available(
    app: typer.Typer,
    config_group_name: str,
) -> None:
    """Raise when a Typer app already owns the config group name."""
    if config_group_name not in _registered_typer_names(app):
        return
    raise RuntimeError(
        "CliRuntime cannot mount the generated config group because "
        f"this Typer app already has a command or group named "
        f"{config_group_name!r}."
    )


def _registered_typer_names(app: typer.Typer) -> list[str]:
    """Return registered command names without discarding duplicate entries."""
    names = [
        group.name for group in app.registered_groups if group.name is not None
    ]
    for command in app.registered_commands:
        if command.name is not None:
            names.append(command.name)
        elif command.callback is not None:
            names.append(typer.main.get_command_name(command.callback.__name__))
    return names


def _ensure_unique_names(names: Sequence[str]) -> None:
    """Reject duplicate command names in the detached proposed root."""
    seen: set[str] = set()
    duplicates: set[str] = set()
    for name in names:
        if name in seen:
            duplicates.add(name)
        else:
            seen.add(name)
    if duplicates:
        raise RuntimeError(
            "AppRC proposed conflicting command names: "
            + ", ".join(sorted(duplicates))
        )


def _is_help_request(tokens: Sequence[str]) -> bool:
    """Return whether tokens are exactly one recognized help option."""
    return len(tokens) == 1 and tokens[0] in _HELP_OPTIONS


def _normalize_action_paths(
    paths: Collection[tuple[str, ...]],
    *,
    field_name: str,
) -> frozenset[tuple[str, ...]]:
    """Return immutable non-empty action paths for one declaration field."""
    normalized = frozenset(tuple(path) for path in paths)
    if () in normalized:
        raise ValueError(
            f"RuntimeIndependentCommand {field_name} must not contain empty "
            "action paths. Use skip_empty=True for bare command groups."
        )
    return normalized


def _matches_any_exact(
    tokens: Sequence[str],
    exact_actions: Collection[tuple[str, ...]],
) -> bool:
    """Return whether tokens match one complete action declaration."""
    return tuple(tokens) in exact_actions


def _matches_any_prefix(
    tokens: Sequence[str],
    action_prefixes: Collection[tuple[str, ...]],
) -> bool:
    """Return whether tokens begin with one declared action prefix."""
    for prefix in action_prefixes:
        if prefix and tuple(tokens[: len(prefix)]) == prefix:
            return True
    return False
