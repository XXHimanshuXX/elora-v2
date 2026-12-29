# Windows Desktop Work

Procedures for driving this Windows PC through ELORA's desktop hands.

## Open and focus an app
1. `desktop.open_app` with a shortcut name (`notepad`, `calc`, `explorer`, `chrome`, `edge`, `cmd`, `powershell`) or a full `.exe` / `.lnk` path.
2. `desktop.windows` to find the new window's `pid` or `title`.
3. `desktop.focus` with that `pid` or a `title` substring before typing.

## See the screen
- `desktop.capture` writes a PNG and returns its path, width, height, and size. Look at the numbers; do not claim what is on screen unless you captured it or the user showed it.

## Type and press keys
- `desktop.type` types literal text into the focused window. Set `enter: true` to press Enter after the text.
- `desktop.key` sends one allowlisted key: `enter`, `esc`, `tab`, `space`, `backspace`, `up`, `down`, `left`, `right`, `alt+tab`, `alt+f4`, `ctrl+c`, `ctrl+v`, `ctrl+s`, `ctrl+a`.

## Safety habits
1. Focus the right window first. Typing goes to whatever window has focus.
2. Prefer typing into a new empty document over editing an existing file with keys.
3. Do not click `alt+f4` or send destructive keys to windows you did not open unless the user asked for that exact action.
4. After acting, capture the screen or list windows to confirm the change before reporting success.
