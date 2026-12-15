An app the user built that has a manifest and no package of its own (a wrapped server, registered with `app-install add`) now counts as one: `app_manifest.user_apps.has_user_built_app` also reads the app records that say this workspace built an app, so the onboarding checklist checks "Build an app" for it and a new chat stops suggesting it.

`app_manifest.user_apps` gains `user_built_app_names`, the apps the user built that the registry holds, which the shell reads to write `user_app_built`.
