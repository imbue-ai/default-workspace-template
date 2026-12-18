The image installs the pinned opencode from its sha256-verified GitHub release tarball instead of opencode's installer, which no longer serves 1.x versions on Linux (it now resolves only the 2.x npm packages), so image builds with the pinned 1.19.5 work again. An x86_64 CPU without AVX2 still gets the baseline build.

The disk_headroom test of a path on another filesystem uses a filesystem the test machine actually tells apart from its disk, so it no longer fails on offload sandboxes whose `/dev` reports the same size as the disk.
