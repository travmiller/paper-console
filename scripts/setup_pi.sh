#!/bin/bash

# Setup script for PC-1 on Raspberry Pi
# Run this with sudo: sudo ./setup_pi.sh

set -e

if [ "$EUID" -ne 0 ]; then 
  echo "Please run as root (sudo ./setup_pi.sh)"
  exit 1
fi

# Prevent the runtime's OTA migration guard from rebooting in the middle of
# initial provisioning. /run is cleared automatically on reboot.
SETUP_IN_PROGRESS_MARKER="/run/pc1-setup-in-progress"
touch "$SETUP_IN_PROGRESS_MARKER"
trap 'rm -f "$SETUP_IN_PROGRESS_MARKER"' EXIT

echo "--- PC-1 Setup ---"

# 1. Set Hostname
CURRENT_HOSTNAME=$(hostname)
DESIRED_HOSTNAME="pc-1"

read -p "Enter desired hostname [default: $DESIRED_HOSTNAME]: " INPUT_HOSTNAME
HOSTNAME=${INPUT_HOSTNAME:-$DESIRED_HOSTNAME}

if [ "$CURRENT_HOSTNAME" != "$HOSTNAME" ]; then
    echo "Setting hostname to $HOSTNAME..."
    hostnamectl set-hostname "$HOSTNAME"
    sed -i "s/127.0.1.1.*$/127.0.1.1\t$HOSTNAME/g" /etc/hosts
    echo "Hostname set. You may need to reboot for it to fully take effect on the network."
else
    echo "Hostname is already $HOSTNAME."
fi

# 2. Configure Serial Port for Printer
# The thermal printer uses GPIO serial. Disable the serial console now; the
# privileged helper later in this script pins /dev/serial0 to the PL011 UART.
echo "Configuring serial port for printer..."

# Disable serial console login service
systemctl stop serial-getty@ttyS0.service 2>/dev/null || true
systemctl disable serial-getty@ttyS0.service 2>/dev/null || true
systemctl mask serial-getty@ttyS0.service 2>/dev/null || true
systemctl stop serial-getty@ttyAMA0.service 2>/dev/null || true
systemctl disable serial-getty@ttyAMA0.service 2>/dev/null || true
systemctl mask serial-getty@ttyAMA0.service 2>/dev/null || true

# Use raspi-config non-interactively to:
# - Disable serial console (do_serial_cons 1 = disabled)
# - Enable serial hardware (do_serial_hw 0 = enabled)
raspi-config nonint do_serial_cons 1
raspi-config nonint do_serial_hw 0

echo "Serial port configured for printer use."

# 3. Install dependencies
echo "Installing dependencies..."
apt-get update
apt-get install -y \
    nginx avahi-daemon python3-venv python3-pip network-manager \
    dnsmasq-base rfkill dnsutils cups cups-client cups-filters \
    tesseract-ocr acl

# Configure journald to stay bounded and SD-card friendly
echo "Configuring systemd journal limits for SD-card longevity..."
mkdir -p /etc/systemd/journald.conf.d
cat > /etc/systemd/journald.conf.d/pc-1.conf <<'EOL'
[Journal]
# Keep logs in RAM by default to reduce SD wear.
Storage=volatile
SystemMaxUse=16M
SystemMaxFileSize=2M
RuntimeMaxUse=16M
RuntimeMaxFileSize=2M
RuntimeKeepFree=32M
MaxRetentionSec=3day
Compress=yes
ForwardToSyslog=no
RateLimitIntervalSec=30s
RateLimitBurst=200
SyncIntervalSec=5m
EOL
systemctl restart systemd-journald

# Disable persistent core dumps (can consume significant space after crashes)
echo "Disabling persistent coredumps..."
mkdir -p /etc/systemd/coredump.conf.d
cat > /etc/systemd/coredump.conf.d/pc-1.conf <<'EOL'
[Coredump]
Storage=none
ProcessSizeMax=0
EOL

# Install storage guard to auto-trim logs/cache if disk usage rises
echo "Installing storage guard timer..."
cat > /usr/local/bin/pc1-storage-guard.sh <<'EOL'
#!/bin/bash
set -euo pipefail

WARN_THRESHOLD="${PC1_STORAGE_WARN_PERCENT:-85}"
ACTION_THRESHOLD="${PC1_STORAGE_ACTION_PERCENT:-90}"

usage_percent() {
    df --output=pcent / | awk 'NR==2 {gsub(/%/, "", $1); print int($1)}'
}

ROOT_USAGE="$(usage_percent)"
if [ "$ROOT_USAGE" -lt "$WARN_THRESHOLD" ]; then
    exit 0
fi

logger -t pc1-storage-guard "Root usage at ${ROOT_USAGE}% (warn=${WARN_THRESHOLD}%). Running cleanup."
journalctl --vacuum-size=8M >/dev/null 2>&1 || true
journalctl --vacuum-time=2d >/dev/null 2>&1 || true
apt-get clean >/dev/null 2>&1 || true
find /tmp -xdev -type f -mtime +3 -delete >/dev/null 2>&1 || true
find /var/tmp -xdev -type f -mtime +7 -delete >/dev/null 2>&1 || true

ROOT_USAGE_AFTER="$(usage_percent)"
if [ "$ROOT_USAGE_AFTER" -ge "$ACTION_THRESHOLD" ]; then
    logger -t pc1-storage-guard "Root usage remains high after cleanup: ${ROOT_USAGE_AFTER}%"
fi
EOL
chmod 0755 /usr/local/bin/pc1-storage-guard.sh

cat > /etc/systemd/system/pc1-storage-guard.service <<'EOL'
[Unit]
Description=PC-1 storage guard cleanup

[Service]
Type=oneshot
ExecStart=/usr/local/bin/pc1-storage-guard.sh
Nice=10
IOSchedulingClass=idle
EOL

cat > /etc/systemd/system/pc1-storage-guard.timer <<'EOL'
[Unit]
Description=Run PC-1 storage guard periodically

[Timer]
OnBootSec=5min
OnUnitActiveSec=6h
RandomizedDelaySec=2min
Persistent=true

[Install]
WantedBy=timers.target
EOL

systemctl daemon-reload
systemctl enable --now pc1-storage-guard.timer
systemctl start pc1-storage-guard.service || true

# Stop and disable standalone dnsmasq service if it exists (we use NM's internal dnsmasq)
systemctl stop dnsmasq 2>/dev/null || true
systemctl disable dnsmasq 2>/dev/null || true
systemctl mask dnsmasq 2>/dev/null || true

# Configure NetworkManager to use dnsmasq for DNS
echo "Configuring NetworkManager for captive portal support..."
mkdir -p /etc/NetworkManager/conf.d
mkdir -p /etc/NetworkManager/dnsmasq.d

# Enable dnsmasq plugin in NetworkManager
cat > /etc/NetworkManager/conf.d/00-use-dnsmasq.conf <<EOF
[main]
dns=dnsmasq
EOF

# Disable WiFi power saving to reduce Pi Zero/Zero 2 W disconnects on
# always-on devices. This is managed by NetworkManager so it persists
# across reboots and reconnects.
cat > /etc/NetworkManager/conf.d/10-wifi-powersave-off.conf <<EOF
[connection]
wifi.powersave=2
EOF

# Restart NetworkManager to apply changes
systemctl restart NetworkManager

# Add user to groups for printer access
echo "Adding $SUDO_USER to 'lp' and 'dialout' groups for printer access..."
usermod -a -G lp,dialout "$SUDO_USER"

# 4. Configure Nginx Reverse Proxy
echo "Configuring Nginx..."
cat > /etc/nginx/sites-available/paper-console <<EOL
server {
    listen 80 default_server;
    server_name _;
    client_max_body_size 3M;

    location / {
        proxy_pass http://127.0.1.1:8000;
        proxy_set_header Host \$host;
        proxy_set_header X-Real-IP \$remote_addr;
        proxy_set_header X-Forwarded-For \$proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto \$scheme;
        
        # WebSocket support
        proxy_http_version 1.1;
        proxy_set_header Upgrade \$http_upgrade;
        proxy_set_header Connection "upgrade";
    }
}
EOL

# Link and reload
ln -sf /etc/nginx/sites-available/paper-console /etc/nginx/sites-enabled/
rm -f /etc/nginx/sites-enabled/default
nginx -t && systemctl restart nginx

# 5. Create Systemd Service
# Attempt to locate the project directory based on script location
SCRIPT_DIR=$( cd -- "$( dirname -- "${BASH_SOURCE[0]}" )" &> /dev/null && pwd )
PROJECT_DIR=$(dirname "$SCRIPT_DIR")
USER_NAME=${SUDO_USER:-$USER}

echo "Configuring Systemd Service..."
echo "Project Directory: $PROJECT_DIR"
echo "User: $USER_NAME"

# Create/Update virtual environment
echo "Checking virtual environment..."
VENV_DIR="$PROJECT_DIR/.venv"

if [ ! -d "$VENV_DIR" ]; then
    echo "Creating new virtual environment..."
    sudo -u "$USER_NAME" python3 -m venv "$VENV_DIR"
fi

# Install/Upgrade dependencies
echo "Installing Python dependencies..."
if [ -f "$PROJECT_DIR/requirements-pi.txt" ]; then
    sudo -u "$USER_NAME" "$VENV_DIR/bin/pip" install -r "$PROJECT_DIR/requirements-pi.txt"
elif [ -f "$PROJECT_DIR/requirements.txt" ]; then
    sudo -u "$USER_NAME" "$VENV_DIR/bin/pip" install -r "$PROJECT_DIR/requirements.txt"
else
    echo "Warning: requirements.txt not found!"
fi

echo "Provisioning optional computer printing support..."
SERVER_BIN=$(awk '$1 == "ServerBin" { print $2 }' /etc/cups/cups-files.conf)
SERVER_BIN=${SERVER_BIN:-/usr/lib/cups}
USER_HOME=$(getent passwd "$USER_NAME" | cut -d: -f6)
if [ -n "$USER_HOME" ]; then
    case "$PROJECT_DIR/" in
        "$USER_HOME/"*)
            setfacl -m u:lp:--x "$USER_HOME"
            ;;
    esac
fi
install -o root -g root -m 0700 \
    "$PROJECT_DIR/scripts/cups/pc1_cups.py" \
    "$SERVER_BIN/backend/pc1"
install -o root -g root -m 0755 \
    "$PROJECT_DIR/scripts/cups/pc1-pdf-to-markdown" \
    "$SERVER_BIN/filter/pc1-pdf-to-markdown"
install -o root -g root -m 0644 \
    "$PROJECT_DIR/scripts/cups/paper-console.ppd" \
    /etc/cups/paper-console.ppd
install -o root -g root -m 0750 \
    "$PROJECT_DIR/scripts/cups/pc1-cups-admin" \
    /usr/local/sbin/pc1-cups-admin

# Check for venv (now guaranteed to exist)
PYTHON_EXEC="python3"
if [ -d "$VENV_DIR" ]; then
    PYTHON_EXEC="$VENV_DIR/bin/python"
    echo "Using venv at $VENV_DIR"
else
    echo "Warning: No venv found. Using system python3."
fi

echo "Provisioning Device Password..."
DEVICE_CONFIG_DIR="/etc/pc1"
DEVICE_PASSWORD_FILE="$DEVICE_CONFIG_DIR/device_password"
DEVICE_MANAGED_FILE="$DEVICE_CONFIG_DIR/device_managed"

mkdir -p "$DEVICE_CONFIG_DIR"
chown root:"$USER_NAME" "$DEVICE_CONFIG_DIR"
# Keep the directory group-writable so the app service user can recreate the
# managed password file after image scrubbing or first-boot recovery.
chmod 0770 "$DEVICE_CONFIG_DIR"

printf '%s\n' "$PROJECT_DIR" > /etc/cups/pc1-project-root.tmp
chown root:root /etc/cups/pc1-project-root.tmp
chmod 0644 /etc/cups/pc1-project-root.tmp
mv /etc/cups/pc1-project-root.tmp /etc/cups/pc1-project-root

if [ -f "$DEVICE_PASSWORD_FILE" ]; then
    DEVICE_PASSWORD=$(tr -d '\r\n' < "$DEVICE_PASSWORD_FILE")
else
    DEVICE_PASSWORD=""
fi

if [ "${#DEVICE_PASSWORD}" -lt 8 ]; then
    DEVICE_PASSWORD=$(PYTHONPATH="$PROJECT_DIR" "$PYTHON_EXEC" - <<'PY'
from app.device_password import generate_device_password

print(generate_device_password())
PY
)
    printf '%s\n' "$DEVICE_PASSWORD" > "$DEVICE_PASSWORD_FILE"
fi

touch "$DEVICE_MANAGED_FILE"
chown root:"$USER_NAME" "$DEVICE_PASSWORD_FILE" "$DEVICE_MANAGED_FILE"
chmod 0660 "$DEVICE_PASSWORD_FILE"
chmod 0640 "$DEVICE_MANAGED_FILE"

echo "Syncing Linux login password with Device Password..."
printf '%s:%s\n' "$USER_NAME" "$DEVICE_PASSWORD" | chpasswd

# Make WiFi script executable
echo "Setting up WiFi AP script..."
chmod +x "$PROJECT_DIR/scripts/wifi_ap_nmcli.sh"
# Ensure the script uses LF line endings (avoid /bin/bash^M issues after editing on Windows)
sed -i 's/\r$//' "$PROJECT_DIR/scripts/wifi_ap_nmcli.sh" || true

echo "Migrating printer serial port to the PL011 UART..."
"$PROJECT_DIR/scripts/wifi_ap_nmcli.sh" ensure-printer-uart

# Give sudo access for WiFi management AND service control (no password required)
echo "Configuring sudo permissions for WiFi management and service control..."
cat > /etc/sudoers.d/pc-1-wifi <<EOL
$USER_NAME ALL=(ALL) NOPASSWD: $PROJECT_DIR/scripts/wifi_ap_nmcli.sh
$USER_NAME ALL=(ALL) NOPASSWD: /bin/bash $PROJECT_DIR/scripts/wifi_ap_nmcli.sh
$USER_NAME ALL=(ALL) NOPASSWD: /usr/bin/bash $PROJECT_DIR/scripts/wifi_ap_nmcli.sh
$USER_NAME ALL=(ALL) NOPASSWD: /usr/bin/nmcli
$USER_NAME ALL=(ALL) NOPASSWD: /usr/bin/rm -f /etc/NetworkManager/dnsmasq.d/captive-portal.conf
$USER_NAME ALL=(ALL) NOPASSWD: /usr/bin/pkill -HUP -f dnsmasq.*NetworkManager
$USER_NAME ALL=(ALL) NOPASSWD: /bin/systemctl restart pc-1.service
$USER_NAME ALL=(ALL) NOPASSWD: /bin/systemctl start pc-1.service
$USER_NAME ALL=(ALL) NOPASSWD: /bin/systemctl stop pc-1.service
$USER_NAME ALL=(ALL) NOPASSWD: /bin/systemctl status pc-1.service
$USER_NAME ALL=(ALL) NOPASSWD: /usr/bin/systemctl restart pc-1.service
$USER_NAME ALL=(ALL) NOPASSWD: /usr/bin/systemctl start pc-1.service
$USER_NAME ALL=(ALL) NOPASSWD: /usr/bin/systemctl stop pc-1.service
$USER_NAME ALL=(ALL) NOPASSWD: /usr/bin/systemctl status pc-1.service
$USER_NAME ALL=(ALL) NOPASSWD: /usr/bin/timedatectl *
$USER_NAME ALL=(ALL) NOPASSWD: /usr/bin/date -s *
$USER_NAME ALL=(ALL) NOPASSWD: /usr/sbin/hwclock --systohc
$USER_NAME ALL=(ALL) NOPASSWD: /usr/sbin/chpasswd
$USER_NAME ALL=(ALL) NOPASSWD: /usr/sbin/ntpdate -s *
$USER_NAME ALL=(ALL) NOPASSWD: /bin/systemctl enable ssh
$USER_NAME ALL=(ALL) NOPASSWD: /bin/systemctl disable ssh
$USER_NAME ALL=(ALL) NOPASSWD: /bin/systemctl start ssh
$USER_NAME ALL=(ALL) NOPASSWD: /bin/systemctl stop ssh
$USER_NAME ALL=(ALL) NOPASSWD: /usr/bin/systemctl enable ssh
$USER_NAME ALL=(ALL) NOPASSWD: /usr/bin/systemctl disable ssh
$USER_NAME ALL=(ALL) NOPASSWD: /usr/bin/systemctl start ssh
$USER_NAME ALL=(ALL) NOPASSWD: /usr/bin/systemctl stop ssh
$USER_NAME ALL=(ALL) NOPASSWD: /usr/bin/raspi-config nonint do_ssh *
$USER_NAME ALL=(root) NOPASSWD: /usr/local/sbin/pc1-cups-admin
EOL
chmod 0440 /etc/sudoers.d/pc-1-wifi

cat > /etc/sudoers.d/pc1-cups-admin <<EOL
$USER_NAME ALL=(root) NOPASSWD: /usr/local/sbin/pc1-cups-admin ""
EOL
chmod 0440 /etc/sudoers.d/pc1-cups-admin
visudo -cf /etc/sudoers

# Remove any user service if it exists (switching back to system service)
echo "Checking for old user service to remove..."
if [ -f "/home/$USER_NAME/.config/systemd/user/pc-1.service" ]; then
    sudo -u "$USER_NAME" systemctl --user stop pc-1.service || true
    sudo -u "$USER_NAME" systemctl --user disable pc-1.service || true
    rm -f "/home/$USER_NAME/.config/systemd/user/pc-1.service"
    sudo -u "$USER_NAME" systemctl --user daemon-reload
fi

cat > /etc/systemd/system/pc-1.service <<EOL
[Unit]
Description=PC-1 Paper Console
After=network.target
# Start limit: max 5 restarts per 300 seconds (5 min), then stop trying
StartLimitIntervalSec=300
StartLimitBurst=5

[Service]
User=$USER_NAME
WorkingDirectory=$PROJECT_DIR
ExecStart=/bin/bash $PROJECT_DIR/run.sh
Restart=always
RestartSec=10
KillSignal=SIGINT
TimeoutStopSec=10
Environment=PYTHONUNBUFFERED=1
Environment=PC1_LOG_LEVEL=WARNING
Environment=UVICORN_LOG_LEVEL=warning
Environment=UVICORN_ACCESS_LOG=0
LogRateLimitIntervalSec=30s
LogRateLimitBurst=200
# Memory limits to prevent runaway processes (256MB is generous for this app)
MemoryMax=256M

[Install]
WantedBy=multi-user.target
EOL

systemctl daemon-reload
systemctl enable pc-1.service
systemctl restart pc-1.service

# Remove unnecessary default user folders (headless device doesn't need them)
echo "Removing default user folders..."
USER_HOME=$(eval echo ~$SUDO_USER)
rm -rf "$USER_HOME/Desktop" "$USER_HOME/Documents" "$USER_HOME/Downloads" \
       "$USER_HOME/Music" "$USER_HOME/Pictures" "$USER_HOME/Public" \
       "$USER_HOME/Templates" "$USER_HOME/Videos" 2>/dev/null || true

# Prevent them from being recreated
mkdir -p "$USER_HOME/.config"
cat > "$USER_HOME/.config/user-dirs.dirs" << 'XDGEOF'
XDG_DESKTOP_DIR="$HOME"
XDG_DOWNLOAD_DIR="$HOME"
XDG_DOCUMENTS_DIR="$HOME"
XDG_MUSIC_DIR="$HOME"
XDG_PICTURES_DIR="$HOME"
XDG_VIDEOS_DIR="$HOME"
XDG_TEMPLATES_DIR="$HOME"
XDG_PUBLICSHARE_DIR="$HOME"
XDGEOF
echo "enabled=False" > "$USER_HOME/.config/user-dirs.conf"
chown -R "$SUDO_USER:$SUDO_USER" "$USER_HOME/.config"

echo ""
echo "=========================================="
echo "         SETUP COMPLETE"
echo "=========================================="
echo ""
echo "Your device will be accessible at: http://$HOSTNAME.local"
echo ""
echo "A reboot is required for serial port changes"
echo "to take effect (required for printing)."
echo ""

read -p "Reboot now? [Y/n]: " REBOOT_CHOICE
REBOOT_CHOICE=${REBOOT_CHOICE:-Y}

if [[ "$REBOOT_CHOICE" =~ ^[Yy]$ ]]; then
    echo "Rebooting in 3 seconds..."
    sleep 3
    reboot
else
    echo ""
    echo "Remember to reboot manually before using the printer:"
    echo "  sudo reboot"
    echo ""
    echo "After reboot, check status with:"
    echo "  sudo systemctl status pc-1.service"
fi
echo "=========================================="
