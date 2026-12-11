# DivSyn Writer (hosted)

The web version of the Divinity Syndrome writer: Yarn scenes and the game's data assets (characters, classes,
manifests, weapons, powers...) for the game's repository, written by hand. It reads the project from GitHub with the
visitor's own token (which never leaves their browser except to api.github.com), runs the writer's Python in the
browser with Pyodide, and saves each change as a commit to the visitor's own branch, `writer/<login>`, for review.

Built by `pages/build_pages.py` in the DivSyn Writer tool: don't edit these files here, they are replaced on every build.
