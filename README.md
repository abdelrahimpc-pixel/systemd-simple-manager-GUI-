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

- **Dark & Light Themes**: Toggle between light and dark modes directly from the main toolbar.

## Screenshots

### Main Window & Live Logs

<img src="assets/main.png"  width="800">

### Create Service & Timer (Dark Mode)

<img src="assets/new_service.png"  width="800">

### Manual Raw Text Editor

<img src="assets/Manual_editing.png"  width="800">

## Requirements

- A Linux distribution running `systemd` (`systemctl`, `journalctl`, `systemd-analyze`)

- Python 3

- Tkinter (`python3-tk`)

- Polkit (`pkexec`) for managing `system`-level units

No external Python packages are required; the application relies solely on the Python standard library.

## Installation

### Option 1: Pre-built Packages (Recommended)

Download the matching package for your distribution from the Releases page (or from the latest successful **GitHub Actions** workflow artifacts), then install it:

- **Debian / Ubuntu / Linux Mint / Pop!\_OS (`.deb`):**

  ```
  sudo apt install ./systemd-gui_*.deb

  ```

- **Fedora / RHEL / Rocky / Alma (`.rpm`):**

  ```
  sudo dnf install ./systemd-gui-*.rpm

  ```

- **openSUSE (`.rpm`):**

  ```
  sudo zypper install --allow-unsigned-rpm ./systemd-gui-*.rpm

  ```

- **Arch Linux / EndeavourOS / Manjaro (`.pkg.tar.zst`):**

  ```
  sudo pacman -U ./systemd-gui-*.pkg.tar.zst

  ```

After installation, launch **Systemd Simple Manager** from your application menu or run:

```
systemd-gui

```

### Option 2: Run from Source

1. Clone the repository:

   ```
   git clone https://github.com/abdelrahimpc-pixel/systemd-simple-manager-GUI-.git
   cd systemd-simple-manager-GUI-

   ```

2. Ensure Tkinter is installed on your system:
   - **Debian / Ubuntu:** `sudo apt install python3-tk`

   - **Fedora:** `sudo dnf install python3-tkinter`

   - **Arch Linux:** `sudo pacman -S tk`

3. Run the application:

   ```
   python3 main.py

   ```

## Building Packages Locally

Use `build-packages.sh` to build `.deb`, `.rpm`, or Arch packages from the repository:

```
chmod +x build-packages.sh
./build-packages.sh --all   # Builds every format supported by installed tools (or nfpm)
./build-packages.sh --deb   # Build .deb only
./build-packages.sh --rpm   # Build .rpm only
./build-packages.sh --arch  # Build .pkg.tar.zst only

```

Packages are saved in the `dist/` directory. GitHub Actions automatically builds and tests package installation across **Ubuntu**, **Fedora**, **openSUSE Leap**, and **Arch Linux** on every push.

## Project Structure

| Path                          | Responsibility                                                                                                     |
| ----------------------------- | ------------------------------------------------------------------------------------------------------------------ |
| `main.py`                     | Application entry point and `python3-tk` availability check                                                        |
| `core/`                       | `systemd` CLI wrappers, distro compatibility, unit file parsing/validation, and `pkexec` privilege handling        |
| `gui/`                        | Tkinter main application window, theming, views (table, split editor, wizard, details, import dialog), and widgets |
| `utils/`                      | Asynchronous background runner and input validators                                                                |
| `build-packages.sh`           | Cross-distro package builder (`.deb`, `.rpm`, `.pkg.tar.zst`)                                                      |
| `.github/workflows/build.yml` | CI workflow to build and test packages on Ubuntu, Fedora, openSUSE, and Arch                                       |
| `assete/`                     | Application screenshots                                                                                            |
| `LICENSE`                     | MIT License                                                                                                        |

**Note:** Most of the code and content in this repository was generated with the assistance of AI. and reviewed/tested by the author

## License

This project is licensed under the MIT License. See the `LICENSE` file for details.
