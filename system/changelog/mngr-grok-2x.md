The workspace image installs xAI's Grok Build CLI (`grok`) 2.0.13 at `/usr/local/bin/grok`. `setup_system.sh` runs the new `system/scripts/install_grok.sh`, which checks the binary against xAI's published sha256, so Docker builds, Lima VMs and an update's re-provision all install it. grok unpacks its runtime (about 380 MB) into `~/.grok/runtime` on the workspace volume at its first start, and agents share it.

`imbue-mngr-grok` is installed with the mngr tool and in the workspace venv. No `[agent_types.grok]` block is registered yet, so nothing in the workspace starts grok.
