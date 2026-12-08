`app-install migrate` converts apps it used to refuse. It compares an old program file with the generated one by what the program runs: its command, apart from how it registers the app (so an app from before manifests, registered by name and icon, converts once it has a manifest), and its environment, apart from the port variable the generated file adds. Every other supervisord setting is the generated file's, and one the old file set differently (`autostart=false`, its own `startretries`) is replaced and listed under `notes`. A routine the conversion moves into the app is no longer also listed as a reference in the app's record, which left the record unloadable.

`app-install check` reports a reference a record lists that breaks a reference's rules, such as a path that no longer exists.

`app-install verify`'s `tests_failed` carries what the failing command printed on both streams, cut to its end, so it shows the failing tests rather than only a warning uv printed.
