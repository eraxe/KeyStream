#!/usr/bin/env python
import os
import sys
import shutil
import subprocess
from pathlib import Path

# Ensure Textual is installed before proceeding
try:
    from textual.app import App, ComposeResult
    from textual.containers import Vertical, ScrollableContainer
    from textual.screen import ModalScreen
    from textual.widgets import Button, Header, Footer, Static, Label
except ImportError:
    print("Error: The 'textual' library is required for this setup script.")
    print("Please install it first by running: pip install textual")
    sys.exit(1)

# --- Configuration: File and Dependency Mappings ---

# Maps local project filenames to their absolute installation paths
SYSTEM_FILES = {
    "keystreamd.py": "/usr/local/bin/keystreamd.py",
    "keystream-tui": "/usr/local/bin/keystream-tui",
    "keystreamd.service": "/etc/systemd/system/keystreamd.service",
}

# User-specific configuration file (for gathering purposes)
USER_CONFIG_FILE = Path.home() / ".config/keystream/config.yaml"

# List of required system dependencies to check for
DEPENDENCIES = ["python", "pip", "systemctl", "keyd"]

# --- Helper Functions ---

def run_cmd(command):
    """Executes a shell command, capturing and returning its output and status."""
    try:
        result = subprocess.run(
            command,
            shell=True,
            capture_output=True,
            text=True,
            check=True
        )
        return True, result.stdout.strip()
    except subprocess.CalledProcessError as e:
        return False, e.stderr.strip()

def is_file_different(src_path, dst_path):
    """Compares two files based on size and modification time."""
    try:
        if not os.path.exists(dst_path):
            return True
        src_stat = os.stat(src_path)
        dst_stat = os.stat(dst_path)
        # Compare size and modification time (with a 1-second tolerance)
        return (src_stat.st_size != dst_stat.st_size or
                abs(src_stat.st_mtime - dst_stat.st_mtime) > 1)
    except FileNotFoundError:
        return True

# --- TUI Screens and App ---

class OutputScreen(ModalScreen):
    """A modal screen to display multi-line output from commands."""
    def __init__(self, title, content):
        # --- FIX: Call super().__init__() FIRST ---
        super().__init__()
        # --- Now it is safe to set attributes ---
        self.title = title
        self.content = content

    def compose(self) -> ComposeResult:
        yield Vertical(
            Label(self.title, classes="title"),
            ScrollableContainer(Static(self.content), id="results"),
            Button("OK", variant="primary", id="button-ok"),
            classes="dialog"
        )

    def on_button_pressed(self, event: Button.Pressed) -> None:
        self.app.pop_screen()

class KeystreamSetup(App):
    """A Textual TUI for managing the Keystream application."""

    CSS_PATH = "setup_style.css"
    TITLE = "Keystream Setup Utility"
    SUB_TITLE = "Select an option to continue"

    def compose(self) -> ComposeResult:
        yield Header()
        yield Vertical(
            Button("Gather Files", id="gather", variant="default"),
            Button("Install Keystream", id="install", variant="primary"),
            Button("Update Keystream", id="update", variant="success"),
            Button("Uninstall Keystream", id="uninstall", variant="error"),
            Button("Check Status", id="status", variant="default"),
            Button("Check Dependencies", id="deps", variant="default"),
            Button("Exit", id="exit", variant="default"),
            id="menu"
        )
        yield Footer()

    async def on_button_pressed(self, event: Button.Pressed) -> None:
        """Handle button press events."""
        actions = {
            "gather": self.action_gather_files,
            "install": self.action_install,
            "update": self.action_update,
            "uninstall": self.action_uninstall,
            "status": self.action_check_status,
            "deps": self.action_check_deps,
            "exit": self.action_quit
        }
        if event.button.id in actions:
            await actions[event.button.id]()
    
    async def action_gather_files(self) -> None:
        """Gathers existing system files into the local project folder."""
        output = ["--- Gathering Files ---"]
        project_dir = Path(__file__).parent

        for local_name, system_path in SYSTEM_FILES.items():
            if os.path.exists(system_path):
                try:
                    shutil.copy(system_path, project_dir / local_name)
                    output.append(f"[SUCCESS] Copied '{system_path}' to project folder.")
                except Exception as e:
                    output.append(f"[ERROR] Failed to copy '{system_path}': {e}")
            else:
                output.append(f"[INFO] System file not found, skipping: {system_path}")
        
        # Also grab the user's config file if it exists
        if USER_CONFIG_FILE.exists():
            try:
                os.makedirs(project_dir / "config_example", exist_ok=True)
                shutil.copy(USER_CONFIG_FILE, project_dir / "config_example/config.yaml")
                output.append(f"[SUCCESS] Copied user config as an example.")
            except Exception as e:
                output.append(f"[ERROR] Failed to copy user config: {e}")

        self.push_screen(OutputScreen("Gather Results", "\n".join(output)))

    async def action_install(self) -> None:
        """Installs the application files to the system."""
        if os.geteuid() != 0:
            self.push_screen(OutputScreen("Error", "Installation requires root privileges.\nPlease run with 'sudo python setup.py'"))
            return

        output = ["--- Installing Keystream ---"]
        project_dir = Path(__file__).parent

        for local_name, system_path in SYSTEM_FILES.items():
            src_path = project_dir / local_name
            if not src_path.exists():
                output.append(f"[ERROR] Source file missing: '{local_name}'. Cannot install.")
                continue
            try:
                os.makedirs(os.path.dirname(system_path), exist_ok=True)
                shutil.copy(src_path, system_path)
                # Make scripts executable
                if "/bin/" in system_path:
                    os.chmod(system_path, 0o755)
                output.append(f"[SUCCESS] Installed '{system_path}'")
            except Exception as e:
                output.append(f"[ERROR] Failed to install '{local_name}': {e}")
        
        output.append("\n--- Configuring Systemd Service ---")
        success, msg = run_cmd("systemctl daemon-reload")
        output.append(f"[INFO] systemctl daemon-reload: {'OK' if success else msg}")
        success, msg = run_cmd("systemctl enable keystreamd.service")
        output.append(f"[INFO] systemctl enable: {'OK' if success else msg}")
        success, msg = run_cmd("systemctl restart keystreamd.service")
        output.append(f"[INFO] systemctl restart: {'OK' if success else msg}")

        self.push_screen(OutputScreen("Installation Results", "\n".join(output)))

    async def action_update(self) -> None:
        """Updates system files from the local project folder."""
        if os.geteuid() != 0:
            self.push_screen(OutputScreen("Error", "Update requires root privileges.\nPlease run with 'sudo python setup.py'"))
            return
            
        output = ["--- Checking for Updates ---"]
        project_dir = Path(__file__).parent
        updated_files = False

        for local_name, system_path in SYSTEM_FILES.items():
            src_path = project_dir / local_name
            if not src_path.exists():
                output.append(f"[INFO] Local file '{local_name}' not found. Skipping.")
                continue
            
            if is_file_different(src_path, system_path):
                updated_files = True
                try:
                    shutil.copy(src_path, system_path)
                    if "/bin/" in system_path: os.chmod(system_path, 0o755)
                    output.append(f"[SUCCESS] Updated '{system_path}'")
                except Exception as e:
                    output.append(f"[ERROR] Failed to update '{local_name}': {e}")
            else:
                output.append(f"[INFO] '{local_name}' is already up to date.")
        
        if updated_files:
            output.append("\n--- Restarting service to apply updates ---")
            success, msg = run_cmd("systemctl restart keystreamd.service")
            output.append(f"[INFO] systemctl restart: {'OK' if success else msg}")
        
        self.push_screen(OutputScreen("Update Results", "\n".join(output)))

    async def action_uninstall(self) -> None:
        """Uninstalls all application files from the system."""
        if os.geteuid() != 0:
            self.push_screen(OutputScreen("Error", "Uninstallation requires root privileges.\nPlease run with 'sudo python setup.py'"))
            return

        output = ["--- Uninstalling Keystream ---"]
        output.append("[INFO] Stopping and disabling systemd service...")
        success, msg = run_cmd("systemctl stop keystreamd.service")
        output.append(f"[INFO] systemctl stop: {'OK' if success else 'Not running'}")
        success, msg = run_cmd("systemctl disable keystreamd.service")
        output.append(f"[INFO] systemctl disable: {'OK' if success else msg}")

        for _, system_path in SYSTEM_FILES.items():
            if os.path.exists(system_path):
                try:
                    os.remove(system_path)
                    output.append(f"[SUCCESS] Removed '{system_path}'")
                except Exception as e:
                    output.append(f"[ERROR] Failed to remove '{system_path}': {e}")
        
        success, msg = run_cmd("systemctl daemon-reload")
        output.append("\n[INFO] Reloading systemd daemon...")
        output.append("--- Uninstallation Complete ---")
        self.push_screen(OutputScreen("Uninstallation Results", "\n".join(output)))

    async def action_check_status(self) -> None:
        """Checks the status of the keystreamd systemd service."""
        success, msg = run_cmd("systemctl status keystreamd.service")
        title = "Service Status"
        if not success and "could not be found" in msg:
            content = "Keystream service is not installed or loaded."
        else:
            # systemctl status returns non-zero code for inactive services, so we show the output regardless
            content = msg
        self.push_screen(OutputScreen(title, content))

    async def action_check_deps(self) -> None:
        """Checks if all required dependencies are installed."""
        output = ["--- Checking Dependencies ---"]
        missing = [dep for dep in DEPENDENCIES if not shutil.which(dep)]
        
        if not missing:
            output.append("[SUCCESS] All system dependencies found.")
        else:
            output.append(f"[ERROR] Missing system dependencies: {', '.join(missing)}")

        self.push_screen(OutputScreen("Dependency Check", "\n".join(output)))

if __name__ == "__main__":
    # Create the CSS file for styling the TUI
    css = """
    Screen {
        align: center middle;
    }
    #menu {
        padding: 1;
        width: 40;
        height: auto;
        border: heavy $primary;
        background: $surface;
    }
    .dialog {
        padding: 1;
        width: 80;
        height: 20;
        border: heavy $primary;
        background: $surface;
    }
    .title {
        text-align: center;
        text-style: bold;
        padding-bottom: 1;
    }
    #results {
        background: $panel;
        height: 1fr;
        border: solid $boost;
    }
    #button-ok {
        width: 100%;
    }
    """
    with open("setup_style.css", "w") as css_file:
        css_file.write(css)

    app = KeystreamSetup()
    app.run()

