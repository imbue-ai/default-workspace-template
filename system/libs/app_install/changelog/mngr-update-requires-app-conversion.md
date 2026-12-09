`app-install migrate --replace-program-files` converts an app whose hand-written program file the generated one would change, once its manifest says how it should run, and lists each line of the old file it drops (`autostart=false`, a `startretries` of its own, an app from before manifests registering by name and icon) under `notes`; it never drops an `environment=` line or a `[program:]` section, which the manifest has to declare. Without it, `migrate` still refuses such an app and says where the two differ. A routine the conversion moves into the app is no longer also listed as a reference in the app's record, which left the record unloadable.

`app-install check` reports a record the manifest library cannot load, such as one listing a reference whose path no longer exists.

`app-install verify`'s `tests_failed` carries what the failing command printed on both streams, cut to its end, so it shows the failing tests rather than only a warning uv printed.
