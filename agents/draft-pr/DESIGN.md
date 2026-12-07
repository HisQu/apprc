# Design for recovering a blocked first installation

Native Linux placement reserves a product data parent for the installation record and the new `appdata` directory. Older profiles can contain configuration and user data directly in that parent. Setup should explain this conflict and, for opted-in products, offer to back up the exact entries before completing a fresh installation.

Path inspection and `app doctor` report the same conflict without writing to disk. Editable registration and native setup offer a private sibling backup by default. The application can identify specific generated entries for separately confirmed disposal. AppRC validates and stages the inventory using installation and resource locks. The installer records consent before moving entries, resumes interrupted work from that record, and disposes of eligible staged entries only after activation.

Acceptance uses disposable Linux profiles. It covers declining recovery, unattended setup, changed inventory, unsafe paths, interrupted moves, failed activation, and preservation of user data.
