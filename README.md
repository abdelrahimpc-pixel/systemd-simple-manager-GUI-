# systemd-simple-manager-GUI

A lightweight desktop GUI built with Python and Tkinter for managing `systemd` services and timers across both `system` and `user` scopes, with zero external PyPI dependencies.

## Features

- **Service & Timer Management**: List, inspect, and control `systemd` services and timers for both `system` and `user` scopes.

- **Split Unit Editor & Guided Wizard**: Create and edit `.service`, `.timer`, and drop-in configuration files using a split-pane editor, a step-by-step unit wizard, and advanced security options.

- **Configuration Validation**: Validate unit files with `systemd-analyze verify` before applying changes.

- **Live Log Streaming**: Monitor real-time unit logs powered by `journalctl`.

- **Backup & Restore**: Export and import unit configurations as `.zip` archives.

- **Safe System Operations**:
  - Atomic file writes to prevent unit file corruption during edits.

  - Batched privilege elevation via `pkexec` to reduce repeated password prompts.

  - Argument-injection protection (`--` delimiter) when invoking `systemctl`.

  - Automatic fallback from `systemctl --output=json` to `--plain` for older `systemd` versions.

- **Responsive Interface**: Runs system commands asynchronously in the background so the UI stays responsive.

## Screenshots

### Main Window & Live Logs

<img src="assete/main.png"  width="800">

### Create Service & Timer (Dark Mode)

<img src="assete/new_service.png"  width="800">

### Manual Raw Text Editor

<img src="assete/Manual_editing.png"  width="800">

## Requirements

- A Linux distribution running `systemd` (`systemctl`, `journalctl`, `systemd-analyze`)

- Python 3

- Tkinter (`python3-tk`)

- Polkit (`pkexec`) for managing `system`-level units

No external Python packages are required; the application relies solely on the Python standard library.

## Installation & Usage

1. Clone the repository:

```
git clone https://github.com/abdelrahimpc-pixel/systemd-simple-manager-GUI-.git
cd systemd-simple-manager-GUI-

```

2. Ensure Tkinter is installed on your system:

- **Debian / Ubuntu:**

  ```
  sudo apt install python3-tk

  ```

- **Fedora:**

  ```
  sudo dnf install python3-tkinter

  ```

- **Arch Linux:**

  ```
  sudo pacman -S tk

  ```

3. Run the application:

```
python3 main.py

```

## Project Structure

| Path      | Responsibility                                                                                                     |
| --------- | ------------------------------------------------------------------------------------------------------------------ |
| `main.py` | Application entry point and `python3-tk` availability check                                                        |
| `core/`   | `systemd` CLI wrappers, distro compatibility, unit file parsing/validation, and `pkexec` privilege handling        |
| `gui/`    | Tkinter main application window, theming, views (table, split editor, wizard, details, import dialog), and widgets |
| `utils/`  | Asynchronous background runner and input validators                                                                |
| `LICENSE` | MIT License                                                                                                        |

## License

This project is licensed under the MIT License. See the `LICENSE` file for details.
