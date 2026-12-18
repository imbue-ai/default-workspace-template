The type-check ratchet checks the project as Linux, the platform workspaces run on, so it also passes on a Mac, where `os.waitid` (a Linux-only call `agent_exec.py` makes) does not exist.
