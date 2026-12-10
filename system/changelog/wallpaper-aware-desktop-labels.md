The app contract gains a hand-over of files from the shell to a page: `shell:attach-files` with an id and the files, which a page takes through `onAttachFiles` and answers with `shell:files-attached`.
The shared Modal takes `scrim: "clear"`, which leaves the page behind it undimmed.
