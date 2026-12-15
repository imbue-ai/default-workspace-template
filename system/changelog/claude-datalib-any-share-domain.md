The Datalib app works in a workspace shared under `imbue.space`. `datalib-http` answered every request there with a `421`, because it answers only to host names it knows; its launcher now lists every sharing domain in `DATALIB_ALLOWED_HOSTS`.

The launcher no longer names the domains that may frame the app. It admits any `https:` page and the laptop's own, and the share gateway or `mngr forward` decides which of those really may, as for every other app.
