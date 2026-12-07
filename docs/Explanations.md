# Explanations

[Documentation](README.md) · [How-to user guides](How-To-User-Guides.md) · [References](References.md) · [Examples](EXAMPLES.md) · [Development](Development.md)

- [Define and resolve settings](#define-and-resolve-settings)
  - [AppRC](#apprc)
  - [Config sections and fields](#config-sections-and-fields)
  - [ResolvedConfig](#resolvedconfig)
  - [Configuration layers](#configuration-layers)
  - [Provenance](#provenance)
- [Save settings and application data](#save-settings-and-application-data)
  - [User dotenv](#user-dotenv)
  - [Secret companions](#secret-companions)
  - [Application paths](#application-paths)
  - [Optional capabilities](#optional-capabilities)
  - [Workspaces](#workspaces)
  - [Layouts](#layouts)
  - [Installation](#installation)
  - [Maintenance](#maintenance)
- [Inspect and edit configuration](#inspect-and-edit-configuration)
  - [ConfigManager](#configmanager)
  - [Application CLI](#application-cli)
  - [Config editor](#config-editor)
  - [Gradio editor](#gradio-editor)
- [Compose and ship applications](#compose-and-ship-applications)
  - [Config bundles](#config-bundles)
  - [Imported dependency settings](#imported-dependency-settings)
  - [Copies, overrides, and reloads](#copies-overrides-and-reloads)
  - [Installed packages and installer builds](#installed-packages-and-installer-builds)
- [How application installation works](#how-application-installation-works)
  - [Four installation routes](#four-installation-routes)
  - [Who prepares and runs the application](#who-prepares-and-runs-the-application)
  - [Activation, repair, and rollback](#activation-repair-and-rollback)
- [Choose tools for local Python applications](#choose-tools-for-local-python-applications)
  - [Why AppRC? Comparison with other distribution tools](#why-apprc-comparison-with-other-distribution-tools)
  - [Why AppRC is especially useful for coding agents](#why-apprc-is-especially-useful-for-coding-agents)
  - [How AppRC fits disposable software](#how-apprc-fits-disposable-software)

This page explains typed settings, independent application paths, optional
workspaces, configuration tools, and application-owned maintenance operations.
A small application can use settings alone or declare one path such as cache.
The installation chapter explains how a host application can reuse those same
declarations when it publishes an installer.


<br>

# Define and resolve settings

<a id="declaration-resolution-and-management"></a>
## AppRC

`rc.AppRC` is the declaration of one application's configuration. Create it
once, usually in the application's `config/app.py`, and import that object
where the application declares or loads settings.

The declaration records the application's identity. For example,
`rc.AppRC(app_id="demo")` identifies settings as belonging to `demo`. If the
application later enables saved settings, AppRC uses that identity to derive
the directory and environment-variable names.

An application can also set [`setup_next_step`](References.md#declarations) to
show an app-supplied next-step message after a user finishes explicit CLI
setup.

Register a [config section](#config-sections-and-fields) on this object with
`@MyRC.config(...)`. Registration tells AppRC which fields belong to the
application. It makes the same field definitions available to configuration
loading, the config editor, and diagnostic commands. Import the modules that
declare the sections before resolving settings.

An `AppRC` declaration does not hold the current value of every setting.
Its two main operations have different jobs:

| Operation | What it creates | What you use it for |
| --- | --- | --- |
| [`MyRC.manage()`](References.md#configmanager) | A [`ConfigManager`](#configmanager) bound to this declaration | [Initialize or edit saved settings](How-To-User-Guides.md#save-a-user-preference). |

The [basic settings example](EXAMPLES.md#settings-without-managed-files) uses
only `resolve()`. The
[user preferences example](EXAMPLES.md#persistent-user-preferences) adds config files.

## Config sections and fields

A config section is a Python class containing related settings. An API client
might have a section for its endpoint and timeout; a report writer might have
another section for its output format. An instance of the class holds the
values used by that part of the application.

Use `rc.Config` for a section that accepts values from environment keys:

```python
import apprc as rc

MyRC = rc.AppRC(app_id="demo")

@MyRC.config("client", prefix="DEMO_")
class ClientSettings(rc.Config):
    timeout: int = rc.field(
        "DEMO_TIMEOUT",
        default=30,
        title="Request timeout",
        explanation_short="Seconds to wait for an API response.",
    )

settings = MyRC.resolve(environment={"DEMO_TIMEOUT": "10"}).build(ClientSettings)
assert settings.timeout == 10
```

The config field connects the Python attribute `timeout` to `DEMO_TIMEOUT`.
The annotation `int` tells AppRC to convert the input string to an integer.
`default=30` supplies a fallback when no configuration layer provides a value.
Without a default, the field is required unless explicitly declared otherwise.
The [field reference](References.md#config-fields) specifies the accepted options.

Field documentation stays next to the field. `title` is its readable name;
`explanation_short` describes it in a table; `explanation_long` provides the
editor's longer explanation. The CLI and editor read these definitions, so an
application does not need to maintain separate lists of settings for each tool.

`choices` restricts accepted string values. `editable=False` prevents normal
editor changes to a field controlled by the application. Set
`restart_required=True` when a saved value only takes effect after restarting
the application. The Textual and Gradio editors mark the setting and repeat
the restart instruction after saving; AppRC does not restart the application.
`secret=True` hides a value in AppRC's display output. A secret value still
exists in memory and may be stored as plaintext in a dotenv file; this flag
does not provide encryption or a credential store. The
[API-key guide](How-To-User-Guides.md#declare-an-api-key) shows a required
secret field.

Use `rc.ConfigBase` for Python-only sections that do not read environment keys.
Both kinds can be fields of a [config bundle](#config-bundles). A section is an
application grouping; it is not a separate dotenv file. The same file can supply
values for several sections.

## ResolvedConfig

`ResolvedConfig` captures setting sources, the selected workspace, and `AppPaths`
for one run. `MyRC.resolve()` reads configuration and bootstrap inputs without
creating directories or changing `os.environ`. The same resolved snapshot keeps
its original layout and path provenance even if settings are refreshed.

`resolved.build(ClientSettings)` uses those values to construct a settings
object. This is where AppRC converts field values and checks required fields.
For example, the string `"10"` becomes an integer timeout; `"ten"` fails conversion.
Application functions can then receive `ClientSettings` and access `settings.timeout`.
They do not need to read environment variables themselves.

An importable client can keep the `AppRC` declaration inside its package and
call `resolve().build(ClientSettings)` when the client is constructed. The
caller then writes `Client()` without importing AppRC. The library still accepts
an already built section when several clients must use one snapshot. The
[importable-client guide](How-To-User-Guides.md#use-apprc-inside-an-importable-client)
shows both sides of this boundary.

There are two separate objects because reading sources and constructing settings
are different tasks. The same `ResolvedConfig` can build several registered
sections from the same inputs. A missing required field in one section does not
prevent the [config editor](#config-editor) from inspecting and repairing it.

<a id="why-explicit-snapshots"></a>
Resolving again creates another `ResolvedConfig`. If a file changes between
the two calls, the second result can contain new values while the first keeps
the values it read. Selecting another workspace also leaves the captured
`AppPaths` unchanged. This permits separate tests or application jobs to use
different settings and working directories in the same Python process.

Passing `environment={}` excludes process environment values. Passing another
mapping supplies controlled inputs, as in the [basic example](EXAMPLES.md#settings-without-managed-files).
Omitting the argument captures the current process environment. The
[resolution reference](References.md#resolution) lists the available options.

Calling a section's constructor directly, such as `ClientSettings()`, reads the
live process environment. It does not read the files chosen by `resolve()`.
Use `resolved.build(...)` when the application uses AppRC's configuration layers.

## Configuration layers

A configuration layer is one source of setting values. AppRC reads layers in
a defined order. A later value for the same environment key replaces an earlier
value; keys absent from the later layer retain their earlier values.

The usual priority, from lowest to highest, is:

| Source | Why it exists |
| --- | --- |
| Python field default | A fallback written beside the field's type and documentation. |
| Packaged `apprc.defaults.env` | Defaults shipped as data inside the application package. |
| [User dotenv](#user-dotenv) | Preferences saved for this user. |
| User [secret companion](#secret-companions) | Secret fields saved for this user; takes priority over the ordinary user dotenv. |
| Selected workspace dotenv | Overrides for the selected workspace. |
| Workspace secret companion | Declared secret fields saved for the selected workspace. |
| Explicit dotenv files | Extra inputs supplied for this invocation. |
| Process environment | Values inherited by the process, often exported by a shell or deployment system. |

For example, a timeout of `30` in Python, `20` in the user dotenv, and `10` in
the process environment produces `settings.timeout == 10`. Editing the user
dotenv to `15` still produces `10` while that environment value is present.
The [precedence example](EXAMPLES.md#explicit-dotenv-precedence) demonstrates this
with distinct values so the winning source is visible.

An application does not need all these layers. Packaged defaults require a
`config_package`; user and workspace files require their respective declarations.
The [dotenv guide](How-To-User-Guides.md#load-dotenv-files) shows how to supply an
explicit file without enabling saved preferences or a workspace.

Constructor arguments override the resolved value for the constructed object.
The [source precedence reference](References.md#source-precedence) also describes
the option that puts explicit files above the process environment, and the rules
for interpolation and missing files.

## Provenance

The resolver combines inputs in priority order, and the built settings retain
the origin of the effective value. This example assumes the usual precedence
and no constructor override.

```mermaid
flowchart LR
    accTitle: Configuration resolution and provenance
    Default["Python timeout default: 30"] --> Resolve["Resolve layers"]
    Saved["User dotenv: 20"] --> Resolve
    Env["Process environment: 10"] --> Resolve
    Resolve --> Build["Build typed settings"]
    Build --> Value["timeout = 10"]
    Build --> Origin["Origin: process environment"]
```

Provenance is the record of where a field's current value came from. It answers
"Why is the timeout 10?" by identifying the process environment as the source,
instead of making the user search every dotenv file.

`settings.provenance_of("timeout")` returns that record. File-based values retain
their source path; packaged defaults retain their package and resource name.
Python defaults, constructor arguments, assignments, and scoped overrides have
their own origin records. The [provenance guide](How-To-User-Guides.md#find-where-a-value-came-from)
shows how to inspect a record, and [References](References.md#provenance-and-lifecycle)
defines the fields it contains.

The [config editor](#config-editor) also displays the contributing layers. A user
can see that an override was saved successfully while a higher-priority environment
value still wins. Provenance explains the effective value; the layer display
helps the user compare the alternatives.

<br>

# Save settings and application data

<a id="capabilities-and-runtime-requirements"></a>
## User dotenv

The user dotenv is `apprc.user.env`, a file of saved preferences for one
application user. Declare `user_dotenv=rc.UserDotenv()` to enable it, and also
enable the config component with `paths=rc.Paths(config=True)`. The requirement
is explicit: user preferences never turn on a path category.

The file is derived from `AppPaths.config_dir`. `MyRC.paths()` inspects the
captured location without creating it; `MyRC.ensure_path("config")` initializes
that category and records `.apprc-owner.json` before a managed write. See the
[path reference](References.md#application-paths) for native and single-root
placement. Missing optional files contribute no values when resolving.

## Secret companions

A secret companion is a private dotenv file beside a managed layer. For
`secret=True`, `ConfigManager` writes user values to `apprc.user.secret.env` and
workspace values to `apprc.workspace.secret.env`. Each companion is read after
its ordinary dotenv, so secrets override ordinary assignments in that same
layer. The [secret guide](How-To-User-Guides.md#save-and-repair-secret-settings)
covers deliberate secret repair and movement within the current secret workflow.

AppRC saves newly entered string secrets exactly as supplied, including
surrounding whitespace and text such as `${VAR}`. The saved assignment uses an
AppRC literal comment so preview and reload read the same value. Existing
unmarked dotenv assignments keep their interpolation behavior when read or
moved by secret migration.

AppRC does not encrypt these files. On Linux and macOS, the parent directory
must be mode `0700` and the file `0600`; on Windows AppRC checks access by
ordinary other users. `config secrets repair` changes permissions only after
the user requests repair. A workspace archive omits its secret companion and
refuses to include declared secret assignments left in an ordinary workspace
dotenv. A separate deliberate backup of secrets remains the user's
responsibility.

## Application paths

`Paths` is an opt-in declaration, not a record of existing directories:

```python
import apprc as rc

MyRC = rc.AppRC(
    app_id="demo",
    paths=rc.Paths(config=True, appdata=True, cache=True, state=True),
    layout=rc.Layout.native(),
    user_dotenv=rc.UserDotenv(),
)

locations = MyRC.paths()
config_dir = MyRC.ensure_path("config")
```

The four booleans enable config, appdata, cache, and state independently. Logs
are subordinate to state, not a fifth enabled category. With all booleans false,
path resolution still returns an `AppPaths` record whose locations are `None`.
`AppPaths.require(kind)` raises `ValueError` for a disabled location.

`AppPaths` captures the chosen layout, source, absolute component locations, and
an installation snapshot for one invocation. `paths()` is read-only: it neither
creates directories nor repairs ownership. `ensure_path(kind)` creates only the
requested enabled root, privately, and writes a `.apprc-owner.json` marker containing
`schema_version: 1`, `app_id`, and category. `ensure_path("state")` does not
create logs; `ensure_path("logs")` initializes only the log location, with state
ownership initialized first when logs are nested within state.

Creation refuses symlinks/junctions, overlapping category roots, mismatched
markers, and nonempty unowned directories. `adopt=True` on `ensure_path` is the
explicit choice to claim a nonempty unowned root; it does not move or delete its
contents. `config setup --adopt` provides explicit config adoption. Ordinary
settings edits do not adopt unrelated directories. Read-only path inspection
diagnoses unsafe locations without creating markers or changing files.

No code scans old locations as fallback. A path declaration alone does not
enable `UserDotenv`, workspaces, or a provider operation. Ordinary application
code can obtain an enabled directory and use its own database/files; maintenance
providers are needed only for supported app-specific backup, restore, prune,
clear, or reset operations. AppRC does not expose resource initialization or
generic purge as CLI commands; Python `ensure_path` and the maintenance planning
and apply APIs remain available.
## Optional capabilities

Start with typed settings. Declare each managed resource you need. Persisting
preferences and registering named workspaces both use the config resource.
A direct workspace can open a user-owned directory without a registry.

```mermaid
flowchart LR
    accTitle: Optional capabilities and their prerequisites
    App["AppRC declaration"] --> Settings["Typed settings"]
    App --> Paths["Paths"]
    App --> Direct["Direct workspace"]
    Paths --> Config["config=True"]
    Paths --> Other["Independent appdata, cache, and state flags"]
    Config --> User["UserDotenv can save preferences"]
    Config --> Names["Workspaces can store a named registry"]
```

When an enabled feature initializes its files, they live with the resource that
owns them. Workspace registry entries point to the user's workspace directories.
Installation has its own authority even for applications with no managed paths.

```mermaid
flowchart TD
    accTitle: Feature-dependent data locations
    Paths["Enabled Paths categories"] --> Config["Config directory, if enabled"]
    Paths --> Other["Appdata, cache, and state, each optional"]
    Config --> Preferences["User dotenv and optional secret companion"]
    Config --> Registry["Named workspace registry, if enabled"]
    Registry --> Root["User-owned workspace directory"]
    Root --> Workspace["Workspace dotenv and project files"]
```

See the [example profiles](EXAMPLES.md#choose-a-setup) for concrete
combinations and the files they produce.

## Workspaces

`Workspaces(selector_env_key=None, registry=True)` declares optional selection
of an application's working directory. A registered workspace has a name, a
root, and a config overlay; its selection affects workspace settings and
`ResolvedConfig.workspace`, never `AppPaths`. Registry-backed workspaces require
`Paths(config=True)`, because the registry is `apprc.toml` in the config root.
The new TOML has `schema_version = 1`, `selected_workspace`,
`[workspaces.NAME] root = ...`, and `[archived_workspaces.NAME] archive/source_root`.

`MyRC.workspaces()` returns a `WorkspaceManager` for explicit list, register,
select, rename, repoint, move, remove, archive, and restore operations.
`initialize_workspace(root)` prepares a direct workspace root by creating
`apprc.workspace.env`; it writes no config or registry file, and creates no
secret companion until needed. Removing a registry entry does not delete its
payload. New registered roots may not overlap AppRC-managed category roots. A
workspace dotenv is `apprc.workspace.env`; secret assignments use
`apprc.workspace.secret.env`. Config scope `workspace` writes to the currently
selected workspace.

`Workspaces(registry=False)` permits a direct directory selector without config,
registry reads, or registration prompts. Relative direct selectors resolve
against invocation current working directory. Call
`WorkspaceManager.initialize_workspace(root)` before selecting a new direct
root; `workspace init PATH` and `workspace info PATH` are the corresponding CLI
commands. Named selectors fail with
`ValueError("Named workspaces require a registry.")`; direct mode does not offer
registration persistence.

The selector defaults to `<PREFIX>_WORKSPACE`. Invocation `ResolveOptions.workspace`
or `--workspace` wins over the selector environment/file values and saved
registry default. Workspace selection is independent of the layout bootstrap
pair. See [selection precedence](References.md#workspace-selection) and the
[workspace guide](How-To-User-Guides.md#select-a-workspace).

## Layouts

`Layout.native()` uses platformdirs user locations for each enabled category.
`Layout.single_root(root)` resolves `root` once against invocation current
working directory and maps enabled categories to `root/config`, `root/appdata`,
`root/cache`, and `root/state`, with logs under `root/state/logs`. Disabled
components remain `None` in either layout. Native category suffix rules are
independent, so enabling another category does not relocate existing ones.

Layout bootstrap controls are `<PREFIX>_LAYOUT` and `<PREFIX>_ROOT`. The
normalized application ID supplies the prefix unless `bootstrap_env_prefix` is
set. Invocation `Layout` has highest priority. Otherwise AppRC selects one whole
raw layer containing either nonblank control and interprets only that layer's
pair: root alone means single-root; `native` with root in the same pair is an
error; higher-layer `native` ignores lower-layer root. Process environment
normally outranks explicit dotenv files in reverse argument order; setting
`env_file_overrides_os_environ=True` reverses that layer precedence. A managed
dotenv cannot relocate itself. When no explicit layout control wins, valid saved
installation placement outranks the source declaration and native fallback.
`AppPaths.source` records invocation, environment, installation, declaration, or
default selection. Invocation overrides do not rewrite the saved record. See the
complete [bootstrap reference](References.md#layout-bootstrap).

**How AppRC selects a Directory layout**

```mermaid
flowchart TD
    accTitle: Directory layout selection and source
    Start["Resolve layout"] --> Invocation{"Explicit invocation Layout?"}
    Invocation -->|Yes| Chosen["Use it and record the source"]
    Invocation -->|No| Layer{"Winning raw layer has a layout or root?"}
    Layer -->|Yes| Pair["Interpret that layer's layout and root together"]
    Pair --> Chosen
    Layer -->|No| Saved{"Saved installation authority?"}
    Saved -->|Valid placement| Chosen
    Saved -->|Invalid| Recover["Report the authority error"]
    Saved -->|Absent| Default["Use the declaration or OS-native default"]
    Default --> Chosen
```


## Installation

Installation metadata preserves the choices needed to reconnect application
files, repair a managed program, and run its saved uninstaller. It is separate
from disposable operational state and from the Python environment containing the
program. Clearing logs or cache cannot erase those installation choices.

The model separates these lifetimes:

| Part | Owner and lifetime |
| --- | --- |
| Program and dependencies | A managed, locked runtime slot, or a developer-owned checkout environment registered without transferring ownership. |
| Config | Application-managed preferences and separately protected secrets; preserved across upgrades. |
| Appdata | Application-managed user work, such as databases and annotations; preserved and backed up. |
| Cache | Regenerable data; safe cleanup still requires ownership-aware application behavior. |
| State | Disposable operational history, logs, window positions, and similar state that can survive a reboot. |
| Installation | Fixed native authority, recorded resource locations, active runtime, owned integrations and recovery checkpoints. |
| Workspaces | User-controlled project inputs and outputs, outside installation and resource cleanup. |

Single-root groups only the enabled config, appdata, cache and state components.
It does not move the Python environment, and it does not make the installation
fully portable. Installation support stays at one native per-user/app address:

| Platform | Installation directory |
| --- | --- |
| Windows | `%LOCALAPPDATA%/<app-id>/installation` |
| Linux | `${XDG_DATA_HOME:-~/.local/share}/<app-id>/installation` |
| macOS | `~/Library/Application Support/<app-id>/installation` |

`installation.json` is the only installation authority. `.apprc-owner.json`
continues to identify resource ownership; it is not another receipt or locator.
Installation is not a `Paths` boolean and does not enable appdata. An application
can declare only cache, or no managed resources at all, while using installation
support.

**Fixed authority and independently placed resources**

```mermaid
flowchart LR
    accTitle: Fixed installation authority and application resources
    Address["Fixed native installation directory"] --> Record["installation.json"]
    Record --> Runtime["Active runtime or editable checkout reference"]
    Record --> Placement["Saved resource placement"]
    Placement --> Native["OS-native Directory layout"]
    Placement --> Root["Single-root Directory layout"]
    Native --> Enabled["Enabled config, appdata, cache, and state"]
    Root --> Enabled
```


`MyRC.installation().inspect()` reads this address without resolving business
settings or creating files. A missing record means an unmanaged installation:
ordinary `pip install -e .` remains usable without uv or a bootstrap record.
Malformed, wrong-identity, unsupported or pending authority is instead an
explicit recovery condition, not permission to silently select another store.
The always-mounted `app paths` and `app doctor` commands provide the corresponding
CLI inspection. `app doctor` exits 1 for an error check or unusable installation;
warnings exit 0. `--verbose` adds paths, configuration, resource, and host
details, while `--json` returns the structured status/checks/installation
envelope.

Installation authority uses strict schema `3`. Older managed records and
Buildben receipts are not adopted or translated. This does not migrate or erase
configuration, appdata, or workspace contents; those have independent ownership
and lifetimes. An upgrade from older authority requires the explicit
[reinstallation procedure](How-To-User-Guides.md#migrate-existing-applications),
not a schema-number edit or automatic fallback.

When saved placement wins, AppRC uses the recorded absolute locations—even for
OS-native mode. Changing `XDG_CONFIG_HOME` or a cache base does not silently
repoint that installation. Changing the installation discovery base itself, such
as `XDG_DATA_HOME` or the OS profile, requires explicit relocation; AppRC does not
search other profiles. A saved helper operates against its adjacent record.

Saved native management code is not installation configuration.
`installation.json` owns the stable executable, captured resource placement and
active runtime selection. Managed commands execute that recorded slot's absolute
entrypoint; neither shell activation nor a changed checkout selects a runtime.
Core maintenance uses the same AppRC implementation from the native archive,
not a second implementation or an application-environment import. Application
hooks cross the explicit runtime bridge only when needed. See the
[saved-support reference](References.md#installationmanager).

An installer offers the layout on first install and retains it on reinstall.
An explicit switch records earlier owned locations as retired resources; it
does not automatically move arbitrary databases or project data. Linux's old
native appdata parent needs an explicit ownership-preserving migration before
using the new `appdata/` child beside `installation/`.

The [uninstall guide](How-To-User-Guides.md#remove-a-managed-program)
defines the CLI's removal and retention choices. The
[installation reference](References.md#installationmanager) describes the
lower-level program-only removal contract and the resulting authority.

Install, repair and removal serialize through the installation operation lock.
Resource and shared-workspace writes keep their stable sibling locks, so two
invocations addressing the same explicit root still coordinate even if their
native discovery bases differ. An old process cannot recreate resources after
its captured installation generation has been retired; it must restart.

## Maintenance

`AppRC.maintain(..., handlers=MaintenanceHandlers(...))` supplies explicit
category handlers. Semantic backup, restore, prune, clear, reset, and purge
operations are available only when their operation is supplied. Providers for
disabled categories are declaration errors. `AppDataOperations`,
`CacheOperations`, and `StateOperations` use named fields rather than arbitrary
operation dispatch.

In the CLI, these operations appear under the nested `app` maintenance group:
`app data backup/restore`, `app cache prune/clear`, and `app state prune/reset`.
Each command exists only when that provider operation is supported. Installation
management enables editable registration. Managed runtime recovery runs through
the native command or matching setup executable.
The [CLI reference](References.md#terminal-commands) describes when installation
can also call a native installer.

Python purge planning lists exact managed files and empty directories, tracks a
revision, and refuses unknown or unowned contents. Apply rechecks markers,
boundaries, links, and revisions immediately before dispatch; provider
operations repeat freshness and lease checks under their coordination lock.
It never grants permission to delete a single-root parent or a workspace.
Multiple roots are not an atomic transaction; partial and skipped results are
reported. Missing roots produce empty plans without creating markers. The
[maintenance reference](References.md#maintenance) documents result shapes.

<br>

# Inspect and edit configuration

<a id="interfaces-and-shared-operations"></a>
## ConfigManager

`ConfigManager`, returned by `MyRC.manage()`, performs operations on settings
files and current secret workflows. Creating it does not write. `inspect()`
reports field values and individual problems; `setup(*, adopt=False)`
initializes only enabled user configuration. Workspace registration is owned by
`WorkspaceManager`, not config setup.

An edit has an explicit review step. `plan_update()` validates the value and
records the target revision; `preview_edit()` shows effective settings;
`apply_edit()` writes only if the file still matches that revision. Editing a
file does not change an earlier resolved snapshot. Atomic replacements and
cross-process locks protect managed writes, but multiple filesystem roots are
not one transaction. See [management reference](References.md#configmanager).
## Application CLI

`rc.cli.mount_app_cli(app, MyRC, ...)` mounts available groups and returns a
mapping of groups to their actual mounted paths, such as `config`, `workspace`,
`app`, `app.data`, `app.cache`, and `app.state`. Resource extensions are
registered before empty groups are filtered. The maintenance group defaults to
`app`; `maintenance_group_name` renames it, while `maintenance_help_panel`
defaults to `AppRC: Commands`. The function owns the root callback and rejects
replacement of an existing callback. Applications that own a callback use
`CliRuntime.prepare()` and its `mount_app_groups()` method. Both routes use one
captured bootstrap/path snapshot. Maintenance and workspace commands skip
business-state construction while retaining that snapshot.

The `app` group is always mounted and contains `paths` and `doctor`. The
`config` and `workspace` groups are conditional on their declarations.
`config setup [--adopt] [--yes/-y]` initializes only user configuration, reusing
config-only initialization and user-dotenv setup. The app group exposes
`app data backup/restore`, `app cache prune/clear`, and `app state prune/reset`
only for supported provider operations. Set `installation_management=True`
to enable editable registration. A distribution-enabled checkout can also use
its authoring backend for a Source Build. An explicit `installer_entrypoint`
takes precedence for that route.

A host may provide `launcher_spec` and `launcher_handlers` to add root `launch`,
which opens the existing Textual management launcher. It is not the host's
foreground command launcher or saved distribution launch support. Root help
panels are opt-in through `typer.Typer(cls=rc.cli.AppRCRootGroup)` and appear in
order as `Commands`, `Options`, `AppRC: Commands`, `AppRC: Runtime Options`,
and `Help & Completion`. Host headings and borders are cyan, AppRC headings
and borders are magenta, and common help/completion is dim. See
[root help and runtime options](References.md#root-help-and-runtime-options)
for color controls; nested help remains standard.

Diagnostics run only explicitly supplied `host_diagnostics` and
`resource_diagnostics`; resource diagnostics additionally require
`resource_group_extensions`. No provider info operation runs implicitly.
`app doctor` exits 1 for an error check or unusable installation; warnings exit
0. `--verbose` adds paths, configuration, resource, and host details, while
`--json` returns the structured status/checks/installation envelope. See
[composition arguments](References.md#composition-arguments),
[root help and runtime options](References.md#root-help-and-runtime-options),
[commands](References.md#command-tree), and
[doctor and paths JSON](References.md#doctor-and-paths-json).

## Config editor

The Textual `ConfigEditorApp` displays registered settings, explanations,
effective values, and their contributing layers. It edits user or workspace
overrides through `ConfigManager`; a workspace registry is supplied separately
through `WorkspaceManager`. Opening the editor does not initialize application
state. Setup and save actions call managers explicitly.

## Gradio editor

`apprc_gui.ConfigEditor(manager, workspace_manager=None, *, section_renderers=None)`
embeds settings controls
in an application-owned Gradio `Blocks`. `manager` is a `ConfigManager`.
Registry-backed workspace controls require the separate `WorkspaceManager`;
they fail clearly if it was not supplied. The editor does not build the
application runtime or initialize appdata/cache.


<br>

# Compose and ship applications

## Config bundles

A config bundle is a dataclass whose fields contain config sections. It is useful
when an application has several sections and wants to pass them together. For
example, `config.client.timeout` and `config.output.format` keep the API-client
and output settings separate while giving the application one object to pass
to its top-level function.

Register the dataclass with `@MyRC.bundle`. Give its fields the registered section
types and their normal default factories. `resolved.build(ApplicationConfig)`
constructs those sections using the same `ResolvedConfig`. A bundle is optional;
a small application can pass a single settings object directly.

The [bundle guide](How-To-User-Guides.md#pass-several-settings-sections-together)
builds two sections together. The
[larger application example](EXAMPLES.md#several-sections-and-temporary-overrides)
also shows how to pass the bundle to application code. Custom factories have
additional requirements described in [References](References.md#config-bundles).

## Imported dependency settings

An imported config binding connects one dependency's registered config section
to fields owned by a parent `AppRC`. This lets a host choose the names, defaults,
documentation, and secret metadata that appear in its own settings tools while
the dependency keeps its standalone namespace and config class.

The parent opts in with
[`AppRC.import_dependency_config()`](References.md#dependency-config-imports).
It selects one leaf section, declares the parent-owned fields, and maps the
dependency fields the host wants to expose. Several compatible fields can share
one parent field; for example, two model fields can use one host-selected model
name. Omitted dependency fields keep their Python defaults and are not added to
the parent's settings schema. Each parent can import the same dependency
section with a different map. The dependency class and its AppRC registration
are not changed.

In parent mode, AppRC reads values from the parent's resolved layers. It does
not use the dependency's ambient environment, user dotenv, workspace files, or
bundle registrations. Dependency packaged defaults are excluded unless the
parent opts in; selected values then sit below the parent's packaged defaults.
The parent's [field metadata and provenance](#provenance) describe the value
that the dependency receives.

When an imported section requires a workspace, the parent must declare
`workspaces=rc.Workspaces()` and select a valid parent workspace before building
that section. Inspection leaves its fields inactive until selection. The
parent's selected workspace layer can supply mapped settings; the dependency's
selector, registry, user files, workspace files, and layout bootstrap keys
remain excluded. The host passes any workspace paths required by the dependency
through its normal integration API.

`ResolvedConfig.build(binding)` constructs the dependency section from that
parent snapshot. A parent config bundle can also declare the dependency class as
a child; AppRC injects that child from the same snapshot. Calling the bundle's
constructor directly reports that an imported child requires the parent's
`ResolvedConfig`. The
[dependency-import guide](How-To-User-Guides.md#import-settings-from-a-dependency)
shows both forms. Imported instances cannot read the dependency's live process
environment through `reload()` or `bind_from_env()`; resolve the parent again
to build an updated instance, or use `reload_from()` with a snapshot containing
the same imported binding.

## Copies, overrides, and reloads

Settings objects are mutable Python objects with AppRC validation and provenance.
They are separate from the `ResolvedConfig` that supplied their inputs.
An explicit constructor argument or later assignment can change a field without
changing any dotenv file.

`settings.scoped(timeout=5)` creates a copy with a temporary override. This lets
one operation use a shorter timeout while other operations keep the original
settings. The [override guide](How-To-User-Guides.md#reload-settings-or-use-temporary-overrides)
demonstrates this with assertions.

`settings.reload_from(MyRC.resolve())` reads newly resolved inputs. AppRC validates
the candidate values before changing the settings object. By default, intentional
Python overrides remain authoritative; `override_python_values=True` also replaces
those. A failed reload keeps the previous values and provenance.

For dependencies that only read environment variables, `export_environment()`
provides an [explicit export operation](How-To-User-Guides.md#supply-settings-to-environment-only-code).
It changes the process environment. Normal `resolve()` and `build()` calls do not.

<a id="distribution-ownership"></a>
## Installed packages and installer builds

`apprc-core` provides the configuration and noninteractive management code.
`apprc` installs the matching core plus the dependencies for the CLI and Textual
editor. Both use `import apprc`. `apprc-gui` owns the Gradio editor and depends on
the same `apprc-core` version. The [installation instructions](../README.md#installation)
explain which distribution to choose; maintainers can inspect the
[package ownership rules](Development.md#source-ownership).

The optional distribution authoring APIs build one native setup executable per
supported platform. Each setup contains the shared AppRC management
implementation and a verified project snapshot, including `pyproject.toml`,
`uv.lock`, workspace sources and any prebuilt frontend assets. Dependency
installation remains uv's responsibility: AppRC does not compile a private
wheelhouse or inject a second dependency graph.

Applications keep authored build composition in `<app>_distr`. Builds write
final executables and `SHA256SUMS` to ignored `dist/`, with intermediates under
`.cache/apprc/`. They do not generate installer programs in the source tree.
Buildben can seed this structure, but AppRC does not require Buildben.

A release package contains the platform executables and the checksums used to
verify them. Publication makes the executable available as an RBE. If configured,
the build also generates the One-line installer (OLI) scripts for the publisher
to host. See the [distribution reference](References.md#distribution-generation)
and [authoring guide](How-To-User-Guides.md#prepare-a-release-package).

<br>

# How application installation works

## Four installation routes

Start with the asset or checkout available to you. Three routes run a
native setup and produce a release installation. The Editable Source Checkout
(eSC) route instead registers an existing project and environment.
With a declared Preview, an [editable checkout can register both products](How-To-User-Guides.md#register-editable-preview).
Their commands open different resource locations, and both use the same code
and dependency environment. An update of that checkout refreshes both matching
registrations.

On Linux, earlier apps may have placed files directly in the native data
parent. A first installation can only use the new child layout after resolving
those entries. For an opted-in app, a [clean start](How-To-User-Guides.md#start-fresh-when-legacy-linux-data-blocks-setup)
backs up the reviewed legacy entries and initializes fresh resources. The app
owns any procedure that imports legacy data into those resources.

```mermaid
flowchart TD
    accTitle: Four installation routes, two installation modes, and two Directory layouts
    OLI["One-line installer (OLI)"] -->|Verifies and runs| RBE["Released Binary Executable (RBE)"]
    RBE --> Runtime["AppRC installation runtime"]
    SB["Source Build (SB)"] --> Local["Local executable"]
    Local --> Runtime
    Runtime --> Release["Release installation"]
    ESC["Editable Source Checkout (eSC)"] --> Register["Register existing checkout and .venv"]
    Register --> Editable["Editable installation"]
    Release --> Placement["Saved resource placement"]
    Editable --> Placement
    Placement --> Native["OS-native Directory layout"]
    Placement --> Root["Single-root Directory layout"]
```

The One-line installer uses the application's latest published release.
Running the Released Binary Executable directly reaches the same runtime.
Source Build starts with an authored checkout and hands off to a verified
local executable. Use the [installation guide](How-To-User-Guides.md#install-and-recover-applications)
for the steps and the [terminology reference](References.md#installation-terminology)
for the exact distinction between route, installed result, and layout.

## Who prepares and runs the application

The publisher prepares the snapshot and executable. PyApp bootstraps the
AppRC installation runtime. That runtime uses uv to sync the selected app
environment, records the installation, and prepares the stable command.
Application hooks run in the application environment when the lifecycle needs
them.

```mermaid
flowchart TD
    accTitle: Components of a release installation
    Publisher["Application publisher"] --> Setup["Native setup with a locked snapshot"]
    Setup --> Bootstrap["PyApp bootstrap"]
    Bootstrap --> Runtime["AppRC installation runtime"]
    Runtime --> UV["uv sync of the application environment"]
    UV --> Slot["Validated runtime slot"]
    Runtime --> Authority["Activate slot in the installation record"]
    Slot --> Authority
    Authority --> Command["Stable installed command"]
    Command -->|Normal app commands| Slot
    Command -->|Core repair and uninstall| Runtime
```

The stable command stays outside replaceable environments, so core diagnosis,
repair, and removal can start independently. Ordinary commands run in the active
slot. A zero-argument invocation runs the action chosen by the application's
entry point. The optional Textual launcher is a separate app capability.
[Default action and shortcut authoring](Development.md#choose-a-default-action-for-an-installed-command)

Editable registration records a reference to the existing checkout environment.
Ordinary commands and app-dependent helpers need that environment to work.
Use Git and uv to update or repair it.

## Activation, repair, and rollback

An update prepares a new slot from the newer installer. `app recover-runtime`
resumes a saved managed candidate or builds a replacement using the previously
recorded archive and placement. The command continues to use active slot A while
AppRC validates candidate B. Activation
commits the new selection. If an old application process still holds a lease
on A, AppRC defers deletion of that slot.

```mermaid
flowchart TD
    accTitle: Preparing, activating, and retiring a replacement runtime
    Active["Record selects active slot A"] --> Candidate["Prepare candidate B for update or repair"]
    Candidate --> Validate{"Does B validate?"}
    Validate -->|No| Rollback["Restore AppRC changes or preserve recovery state"]
    Validate -->|Yes| Commit["Commit B as active"]
    Commit --> Lease{"Is A still in use?"}
    Lease -->|Yes| Defer["Defer retirement of A"]
    Lease -->|No| Cleanup["Remove owned slot A"]
    Defer -->|When released| Cleanup
```

The installation record is authoritative throughout. A pre-activation failure
can roll back AppRC changes or leave resumable checkpoints. A cleanup error
after activation leaves B selected and is reported separately. Application
callbacks own database compatibility and external side effects. Use the
[recovery procedure](How-To-User-Guides.md#inspect-or-repair-installation)
and [record reference](References.md#installationmanager) for exact behavior.


<br>

# Choose tools for local Python applications

## Why AppRC? Comparison with other distribution tools

> [!TIP]
> **Best fit for AppRC.** You have a local Python app that people need to
> install, configure, update, and eventually remove. Its settings and files
> need to survive a runtime replacement.

[Setup options](#choose-your-apprc-setup) ·
[Lifecycle comparison](#compare-the-app-lifecycle) ·
[Delivery models](#compare-delivery-models) ·
[Coding agents](#why-apprc-is-especially-useful-for-coding-agents) ·
[Disposable software](#how-apprc-fits-disposable-software)

### Choose your AppRC setup

The **SDK alone** adds selected capabilities to an existing app.
An **editable installation** registers a checkout you still develop.
A **release installation** provisions an AppRC-managed runtime from setup.
Use the table to see what AppRC takes care of in each case.
See [Optional capabilities](#optional-capabilities) and [installation routes](#four-installation-routes).

| Capability | SDK alone | Editable installation | Release installation |
| :--- | :--- | :--- | :--- |
| **[Typed settings](#config-sections-and-fields)** | Layered values, validation, provenance | Same declaration | Same declaration |
| **[Settings editors](#inspect-and-edit-configuration)** | Opt-in CLI, Textual, Gradio | Same choices | Same choices |
| **[Local resources](#installation)** | Opt-in config, appdata, cache, state | Recorded placement | Placement retained on update |
| **[Python environment](#who-prepares-and-runs-the-application)** | Your environment | Existing checkout and environment | Locked, managed environment |
| **[Native and one-line setup](#four-installation-routes)** | N/A | N/A | Snapshot + `uv.lock`, optional one-line installer |
| **[Command and shortcuts](How-To-User-Guides.md#run-the-installed-application)** | Your entry point | Registered command, optional shortcut | Stable command, optional shortcut |
| **[Diagnostics](How-To-User-Guides.md#inspect-or-repair-installation)** | Paths and doctor with CLI enabled | Checkout and registration checks | Independent runtime checks |
| **[Update and recovery](References.md#application-update)** | Your workflow | Git and uv checkout refresh | Validate, activate, or recover runtime |
| **[Side-by-side Preview](References.md#preview-identity)** | N/A | N/A | Opt-in identity, command, and resources |
| **[Uninstall](How-To-User-Guides.md#remove-a-managed-program)** | Remove SDK package | Dry run, keep checkout and environment by default | Dry run, optional configuration retention |

<details>

<summary>Settings, paths, and setup details</summary>

**Settings and files.** Save user preferences and secrets, apply workspace
overrides, and choose native paths or a single resource root. Workspaces
remain user-controlled. Apps can supply backup, restore, and cleanup
handlers. See [Application paths](#application-paths) and [Maintenance](#maintenance).

**Release setup.** PyApp starts the installer runtime and uv syncs the locked
dependencies. A one-line installer checks the setup against `SHA256SUMS`.
Windows installs can appear in Installed apps. A Preview smoke test installs,
checks, and removes a fresh Preview. See [how installation works](#how-application-installation-works)
and [Preview and smoke testing](How-To-User-Guides.md#install-a-preview-or-run-a-smoke-test).

</details>

### Compare the app lifecycle

AppRC uses **PyApp to start setup** and **uv to install locked dependencies**.
If users already run a packaged CLI, uv can handle installing and upgrading it.
PyApp can give users an executable that bootstraps the app on first run. AppRC
builds on those tools when you also need settings management and a record of
which files belong to each installation.

**Project-defined** marks behavior supplied by the app or an additional tool.

| Responsibility | **AppRC** | [uv](https://docs.astral.sh/uv/guides/tools/) alone | [PyApp](https://ofek.dev/pyapp/latest/runtime/) alone |
| :--- | :--- | :--- | :--- |
| **Python environment** | **Locked uv environment from setup** | Project lock and sync, or an isolated tool environment | Bootstraps the app on first run |
| **Settings and app-owned files** | **Typed settings, editors, ownership records** | Project-defined | Project-defined |
| **Checkout as an installed app** | **Register the checkout's existing environment** | [Editable tool install](https://docs.astral.sh/uv/reference/cli/#uv-tool-install) in a tool environment | Project-defined |
| **Update and recover** | **Validate before activation, recover via stable command** | Tool upgrade or reinstall | `self update` and `self restore` |
| **Try and remove** | **Separate opt-in Preview and an uninstall preview with a keep-config option** | Tool uninstall | `self remove` |

### Compare delivery models

Start with what the user should receive and where the app should run. An
[AppRC release installation](#how-application-installation-works) starts with
a setup executable that prepares a normal Python environment on the user's
machine. The app keeps its existing entry point and UI. AppRC manages the
installed command and tracks the runtime separately from the app's settings
and data. The AppRC SDK can also supply settings and paths to apps delivered
with another packaging tool.

| Tool | How it delivers the app | Where AppRC helps | When to choose this tool |
| :--- | :--- | :--- | :--- |
| [Briefcase](https://briefcase.beeware.org/en/stable/) | Builds platform-specific packages such as Windows MSI installers and macOS app bundles. | Use the same settings, editors, and diagnostics in a registered checkout and the app users install. | Your distribution channel requires a specific package format or mobile target. |
| [PyInstaller](https://pyinstaller.org/en/stable/operating-mode.html) or [Nuitka](https://nuitka.net/user-documentation/user-manual.html) | PyInstaller bundles Python and dependencies. Nuitka compiles Python code and offers standalone and one-file builds. | Keep an inspectable Python environment. Setup installs from the app's lockfile and can reuse uv's dependency cache. | Users need a bundle that runs without fetching Python packages at install time. |
| [Pinokio](https://desktop.pinokio.co/docs/README.md) | Provides a shared local launcher that discovers apps and runs their install and launch scripts. | Give each app its own setup and command. AppRC keeps a record of its files so users can review what uninstall removes. | Users want to discover and launch several local apps from one place. |
| [Flet](https://flet.dev/docs/publish/) | Packages a Flet app with a Flutter shell for its target platform. | Ship the Python entry point and interface you already have, including a CLI or a local browser UI. | The app uses Flet controls and needs Flet's desktop, mobile, or web build. |
| [Tauri](https://v2.tauri.app/distribute/) | Packages a web frontend in an OS webview with a Rust host and provides platform-specific installers. | Launch the Python app directly, with diagnostics and managed runtime updates that preserve settings. | You need a desktop webview, platform-specific packages, or [signature-enforced updates](https://v2.tauri.app/plugin/updater/#signing-updates). |
| [Replit](https://docs.replit.com/learn/projects-and-artifacts/replit-deployments) or [Lovable](https://docs.lovable.dev/features/publish) | Publishes a web app at a hosted URL that users open in their browsers. | Run the app on each user's machine so it can work directly with their local folders or devices. | Users need one shared URL and a centrally managed workflow. |

> [!NOTE]
> **Release and platform scope.** The matrices describe AppRC `main`.
> Check the SDK or setup version you ship. Release setup may need network
> access or package credentials. Checksums verify download integrity.
> CI runs on Ubuntu. The maintainer reports ongoing manual
> [Windows installation validation](https://github.com/HisQu/apprc/issues/49#issuecomment-7309777829),
> including for `v0.39.2b1`. macOS installation validation remains deferred.
> See [release context](../README.md#release-context-and-upgrades).

## Why AppRC is especially useful for coding agents

One maintenance workflow can serve several agent-built apps. Each app that
upgrades can pick up fixes to the same tested infrastructure. Publishers
still verify their app and target platforms, and own data migrations and
external effects.

| Stage | Reuse across projects | Verify for this app |
| :--- | :--- | :--- |
| **Build** | Typed settings, optional paths and editors, conventional Python environments | Start with the [needed capabilities](#optional-capabilities). Existing Pydantic models receive values through an [explicit handoff](../README.md#works-with-your-existing-application). |
| **Ship** | Snapshot and lockfile, install and update checks | Check the release on the target system with [guided lifecycle tests](How-To-User-Guides.md#validate-installation-on-your-machine). |
| **Maintain** | Stable command patterns, JSON diagnostics, removal dry runs | Check `--help`, inspect `app paths --json` and `app doctor --json`, then review planned changes. |
| **Look up behavior** | Linked Markdown tables and runnable examples | Match a [working setup](EXAMPLES.md#choose-a-setup) and confirm commands and file effects in [References](References.md#terminal-commands). |

## How AppRC fits disposable software

*Disposable software* serves a specific need and can be retired when the
work ends. The right delivery model depends on where the app runs, who
needs to use it, and what should survive it. See [personal tools built on demand](https://a16z.com/disposable-software/)
and [applications with planned retirement](https://www.gartner.com/en/articles/disposable-applications-ai).

### Choose the delivery model

AppRC is useful when a short-lived tool still needs a local installation that
people can return to, update, and eventually remove. Consider who will run
the tool and what they'll need after the work ends.

- **One-off script.** If you only need to rename one batch of files, use a
  [uv script](https://docs.astral.sh/uv/guides/scripts/). Once the script
  finishes, the renamed files are all you need.
- **Installed local app.** Give colleagues a temporary image-review tool
  that reads their local folders. AppRC can give each colleague a local
  installation with saved preferences they can reuse across sessions. The
  interface can open in their browser while the app runs on their machine.
- **Hosted web app.** Give remote colleagues a shared review queue at one
  URL. When the project ends, export the review results the team needs, take
  the site offline, and decide when to delete the stored reviews.

### What AppRC adds to a short-lived local app

- **Share a repeatable setup.** Give users a native setup executable or
  one-line installer. AppRC prepares a standard Python environment from the
  published snapshot and lockfile. See [installation routes](#four-installation-routes).
- **Keep settings and files across releases.** Let users save preferences
  through a settings editor. AppRC tracks app-owned paths separately from
  the replaceable runtime and user-owned workspaces. See [configuration tools](#inspect-and-edit-configuration)
  and [installation lifetimes](#installation).
- **Try changes and recover.** Validate a replacement runtime before
  activating it, or try an opted-in Preview beside the regular app. Use
  `doctor` and runtime recovery to diagnose or repair an installation. See
  [preview setup](How-To-User-Guides.md#install-a-preview-or-run-a-smoke-test)
  and [installation recovery](How-To-User-Guides.md#inspect-or-repair-installation).
- **Retire the app and keep the results.** Export needed files outside the
  managed removal targets. Review what uninstall will delete or keep, and
  retain configuration if a later reinstall should reuse it. See the
  [uninstall dry run](How-To-User-Guides.md#remove-a-managed-program).

The next short-lived app can reuse the same setup, diagnostics, and removal
workflow. See [coding-agent workflows](#why-apprc-is-especially-useful-for-coding-agents).
