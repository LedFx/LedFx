#!/usr/bin/env bash
  # For https://install.ledfx.app. So far that gives people an older copy, which is
  # in LedFx/ledfx-tools and stays as it is. This one is ahead, and takes over once
  # the address leads to it.
  if [ -t 0 ] ; then
    screen_size=$(stty size)
  else
    screen_size="24 80"
  fi
  # Set rows variable to contain first number
  printf -v rows '%d' "${screen_size%% *}"
  # Set columns variable to contain second number
  printf -v columns '%d' "${screen_size##* }"

  # Divide by two so the dialogs take up half of the screen, which looks nice.
  r=$(( rows / 2 ))
  c=$(( columns / 2 ))
  # Unless the screen is tiny
  r=$(( r < 20 ? 20 : r ))
  c=$(( c < 70 ? 70 : c ))

  # The program and the settings share this folder: LedFx keeps its settings
  # there, and the service of every installation so far starts the program there.
  # So never remove the folder, only the program's parts of it.
  # The real folder, if this is a link to another disk: venv refuses a link.
  LEDFX_DIR=$(readlink -f "${HOME:-}/.ledfx")
  PROGRAM_PARTS=(bin include lib lib64 share pyvenv.cfg .gitignore)
  # Where the former program waits until the new one works. On the same disk, so
  # that each part moves at once or not at all.
  FORMER_PROGRAM=$LEDFX_DIR/.former-program
  readonly LEDFX_DIR FORMER_PROGRAM PROGRAM_PARTS

  # This script moves and deletes bin and lib in LEDFX_DIR, perhaps as root. In a
  # wrong folder those are the system's: only go on when it is surely LedFx's.
  right-folder () {
    if [[ "${HOME:-}" != /?* ]] || [ ! -d "$HOME" ]; then
      echo "Your home folder isn't known: HOME is '${HOME:-}'."
    elif [ ! -O "$HOME" ]; then
      echo "$HOME belongs to somebody else. Run this as the user who runs LedFx, without sudo."
    elif [[ "$LEDFX_DIR" != /?* ]] || { [ -L "$HOME/.ledfx" ] && [ ! -e "$LEDFX_DIR" ]; }; then
      echo "$HOME/.ledfx is a link that leads to no folder for LedFx. Is its disk connected?"
    elif [ "$LEDFX_DIR" = "$(readlink -f "$HOME")" ]; then
      echo "$HOME/.ledfx is a link to your home folder. LedFx needs a folder of its own."
    elif [ ! -e "$LEDFX_DIR" ]; then
      return 0 # a new installation
    elif [ ! -d "$LEDFX_DIR" ] || [ ! -O "$LEDFX_DIR" ] || [ ! -w "$LEDFX_DIR" ]; then
      echo "$LEDFX_DIR isn't a folder that belongs to you and that you can write to."
    elif { [ -e "$LEDFX_DIR/bin" ] || [ -e "$LEDFX_DIR/lib" ]; } \
        && [ ! -f "$LEDFX_DIR/pyvenv.cfg" ] && [ ! -d "$FORMER_PROGRAM" ]; then
      echo "$LEDFX_DIR has a folder bin or lib that isn't LedFx's."
    else
      return 0
    fi
    return 1
  }

  SERVICE_FILE=/etc/systemd/system/ledfx.service

  move-program () { # from, to
    local part
    mkdir -p "${2:?}" || return 1
    for part in "${PROGRAM_PARTS[@]}"; do
      if [ -e "$1/$part" ] || [ -L "$1/$part" ]; then
        mv "${1:?}/$part" "${2:?}/" || return 1
      fi
    done
  }

  remove-program () {
    local part
    for part in "${PROGRAM_PARTS[@]}"; do
      rm -rf "${LEDFX_DIR:?}/$part"
    done
  }

  # Whether everything that LedFx needs is there. Without a sound server, as on a
  # computer nobody is logged in to, PortAudio can fail, and the program is fine.
  program-works () {
    "$LEDFX_DIR/bin/python" -I -c '
try:
    import ledfx.__main__
except Exception as error:
    if type(error).__name__ != "PortAudioError":
        raise
'
  }

  stop-service () {
    if [ -f "$SERVICE_FILE" ]; then
      sudo systemctl stop ledfx
    fi
  }

  # A LedFx that somebody started by hand would write its settings again when it quits.
  stop-ledfx-for-new-settings () {
    stop-service
    if pgrep -u "$UID" -f '/bin/ledfx( |$)' > /dev/null; then
      echo "LedFx is still running, and would write your present settings again. Quit it first, then run this script again."
      echo "Nothing was changed."
      start-service
      return 1
    fi
  }

  remove-service () {
    if [ -f "$SERVICE_FILE" ]; then
      sudo systemctl disable --now ledfx \
        && sudo rm "$SERVICE_FILE" \
        && sudo systemctl daemon-reload
    fi
  }

  # Without a program the service would try to start it every 5 seconds for ever.
  start-service () {
    if [ ! -f "$SERVICE_FILE" ]; then
      return 0
    fi
    if [ ! -f "$LEDFX_DIR/bin/ledfx" ]; then
      sudo systemctl disable --now ledfx
      return 1
    fi

    # sudo can ask for the password again, after a long installation
    if ! sudo systemctl restart ledfx; then
      echo "LedFx was NOT started. Start it with: sudo systemctl restart ledfx"
      return 1
    fi
  }

  wait-for-service () {
    if [ ! -f "$SERVICE_FILE" ]; then
      return 0
    fi
    local restarts
    restarts=$(systemctl show ledfx -p NRestarts --value)
    echo "Waiting for LedFx to start"
    for _ in {1..30}; do
      sleep 2
      # Its name: another program can have this port
      if curl -s -m 5 http://localhost:8888/api/info | grep -q LedFx; then
        return 0
      fi
      if [ "$(systemctl show ledfx -p NRestarts --value)" != "$restarts" ]; then
        sudo journalctl -u ledfx -n 20 --no-pager -o cat
        echo
        echo "LedFx is installed, but it doesn't start. The reason is above. It tries again every 5 seconds."
        return 1
      fi
    done
    # If it runs, then on another port, or this computer is slow
    if ! systemctl is-active --quiet ledfx; then
      echo "LedFx is installed, but it doesn't run. Start it with: sudo systemctl restart ledfx"
      return 1
    fi
  }

  install-system-packages () {
    if ! command -v apt-get > /dev/null; then
      echo "This script is for Raspberry Pi OS, Debian and Ubuntu. For other systems see https://docs.ledfx.app"
      return 1
    fi
    echo "Ensuring build environment setup correctly"
    sudo apt-get update
    # pkg-config: without it, python-rtmidi can't be built where it has no wheel.
    sudo apt-get install -y gcc \
            git \
            pkg-config \
            portaudio19-dev \
            pulseaudio \
            python3-pip \
            python3-venv \
            avahi-daemon \
            cmake || return 1
    # 32-bit Raspberry Pi OS: piwheels' NumPy, aubio and Pillow wheels load these.
    if [ "$(dpkg --print-architecture)" = armhf ]; then
      sudo apt-get install -y libopenblas0 ffmpeg libwebpdemux2 || return 1
    fi
  }

  # Right after a cut at any moment, also in here: without the file all-moved, a part
  # that isn't in FORMER_PROGRAM is the former one, in its place, and has to stay.
  put-former-program-back () {
    local part
    if [ ! -d "$FORMER_PROGRAM" ]; then
      return
    fi
    if [ -f "$FORMER_PROGRAM/all-moved" ]; then
      remove-program
      rm "$FORMER_PROGRAM/all-moved"
    fi
    for part in "${PROGRAM_PARTS[@]}"; do
      if [ -e "$FORMER_PROGRAM/$part" ] || [ -L "$FORMER_PROGRAM/$part" ]; then
        rm -rf "${LEDFX_DIR:?}/$part"
        mv "${FORMER_PROGRAM:?}/$part" "${LEDFX_DIR:?}/" || return 1
      fi
    done
    rm -rf "${FORMER_PROGRAM:?}"
  }

  former-program-is-back () {
    if ! put-former-program-back; then
      echo "The LedFx that you had could NOT be put back. The reason is above, and the rest of it is in $FORMER_PROGRAM"
      return 1
    fi
    if [ -f "$LEDFX_DIR/bin/ledfx" ]; then
      echo "The LedFx that you had is back in its place."
    fi
  }

  # Ctrl-C or a closed terminal. People press Ctrl-C twice: finish this first.
  interrupted () {
    trap '' INT TERM HUP
    echo
    echo "Interrupted: LedFx was NOT installed."
    former-program-is-back
    start-service
    exit 130
  }

  # Install the newest LedFx in a new environment. An old one can hold packages that
  # the new LedFx doesn't get along with, or belong to a Python that has gone.
  install-program () {
    local package=ledfx
    # Left by a run that was cut off, before the new program worked
    if [ -d "$FORMER_PROGRAM" ] && ! program-works 2> /dev/null && ! former-program-is-back; then
      echo "LedFx was NOT installed."
      return 1
    fi
    if ! rm -rf "${FORMER_PROGRAM:?}"; then
      echo "LedFx was NOT installed. Delete this folder first, with sudo: $FORMER_PROGRAM"
      return 1
    fi
    if ! install-system-packages; then
      echo "LedFx was NOT installed: a system package is missing. The reason is above."
      return 1
    fi

    trap '' INT TERM HUP # until every part has moved
    stop-service
    # For LED strips on the Pi's SPI pins, which have to be asked for
    if compgen -G "$LEDFX_DIR/lib/python*/site-packages/spidev*" > /dev/null; then
      package="ledfx[spi]"
    fi

    echo "Downloading and installing the latest version of LedFx"
    if move-program "$LEDFX_DIR" "$FORMER_PROGRAM" \
        && touch "$FORMER_PROGRAM/all-moved" \
        && trap interrupted INT TERM HUP \
        && python3 -m venv "${LEDFX_DIR:?}" \
        && "$LEDFX_DIR/bin/python" -m pip install --upgrade pip wheel setuptools \
        && "$LEDFX_DIR/bin/python" -m pip install "$package" \
        && program-works; then
      trap - INT TERM HUP
      rm -rf "${FORMER_PROGRAM:?}"
      return 0
    fi
    trap '' INT TERM HUP
    echo
    echo "LedFx was NOT installed. The reason is above."
    former-program-is-back
    trap - INT TERM HUP
    python-note
    return 1
  }

  # pip takes the newest LedFx that this Python can run, and doesn't say that there is a newer one.
  python-note () {
    if ! python3 -c 'import sys; sys.exit(sys.version_info < (3, 11))'; then
      echo "PLEASE NOTE: this computer has $(python3 --version), and the newest LedFx needs Python 3.11 or newer."
      echo "You get it with a newer system: Raspberry Pi OS or Debian 12 (Bookworm), Ubuntu 24.04, or later."
    fi
  }

  write-service () {
    echo "Installing LedFx Service"
    if [ -f "$SERVICE_FILE" ]; then
      echo "$SERVICE_FILE is written anew. If you changed it, make your changes again."
    fi
    sudo tee "$SERVICE_FILE" > /dev/null <<EOF || return 1
[Unit]
Description=LedFx Music Visualizer
After=network.target sound.target
StartLimitIntervalSec=0

[Service]
Type=simple
Restart=always
RestartSec=5
User=$curruser
Group=audio
ExecStart="$LEDFX_DIR/bin/python" "$LEDFX_DIR/bin/ledfx"
Environment=XDG_RUNTIME_DIR=/run/user/$UID

[Install]
WantedBy=multi-user.target
EOF
    sudo systemctl daemon-reload && sudo systemctl enable ledfx
  }

  install-ledfx () {
    if ! install-program; then
      start-service
      return 1
    fi
    if [ "$1" = "without-settings" ]; then
      move-settings-away
    fi
    curruser=$(id -un)
    IP=$(/sbin/ip -o route get to 8.8.8.8 | sed -n 's/.*src \([0-9.]\+\).*/\1/p')
    echo "Adding $curruser to Audio Group"
    sudo usermod -a -G audio "$curruser"
    if whiptail --yesno "Install LedFx as a service so it launches automatically on boot?" --yes-button "Yes" --no-button "No" "${r}" "${c}"; then
      if ! write-service; then
        echo "LedFx is installed, but its service is NOT. Run this script again, or type $LEDFX_DIR/bin/ledfx to start."
      elif start-service && wait-for-service; then
        echo "LedFx is now running. Please navigate to $IP:8888 in your web browser"
      fi
    else
      remove-service
      echo "LedFx is now installed. Please type $LEDFX_DIR/bin/ledfx to start."
    fi
    echo "If you have no audio devices in LedFx and you're on a Raspberry Pi, please run 'sudo raspi-config' and setup your audio device (System Devices -> Audio)"
    python-note
  }

  update-ledfx () {
    if ! install-program; then
      start-service
      return 1
    fi
    if start-service && wait-for-service; then
      echo "All Updated, enjoy LedFx! Your settings are as they were."
    fi
    python-note
  }

  move-settings-away () {
    local item
    local away
    away=$HOME/ledfx-settings-$(date +%Y%m%d-%H%M%S)
    if ! mkdir "$away"; then
      echo "Your settings could NOT be moved. They are still in $LEDFX_DIR, and LedFx uses them."
      return
    fi
    for item in "$LEDFX_DIR"/* "$LEDFX_DIR"/.[!.]*; do
      if [ -e "$item" ] && [[ " ${PROGRAM_PARTS[*]} " != *" $(basename "$item") "* ]]; then
        if ! mv "$item" "$away/"; then
          echo "NOT all of your settings could be moved. What was moved is in $away, the rest is still in $LEDFX_DIR"
          return
        fi
      fi
    done
    echo "Your former settings are in $away"
  }

  fresh-install () {
    if whiptail --defaultno --yesno "Start again without your settings? They are not deleted, but moved to a folder ledfx-settings-... in your home folder." "${r}" "${c}"; then
      stop-ledfx-for-new-settings && install-ledfx without-settings
    else
      echo "Nothing was changed."
    fi
  }

  delete-config () {
    local away
    away=$LEDFX_DIR/config.json.$(date +%Y%m%d-%H%M%S)
    if ! whiptail --defaultno --yesno "Let LedFx start with a new configuration? The present one is kept as $away" "${r}" "${c}"; then
      echo "Nothing was changed."
      return
    fi
    stop-ledfx-for-new-settings || return 1
    mv "$LEDFX_DIR/config.json" "$away" && echo "Your former configuration is now $away"
    start-service
    echo "Relaunch LedFx to rebuild if you aren't using a service. Otherwise you're good to go."
  }

  backup-config () {
    local copy
    copy=$HOME/ledfx-config-$(date +%Y%m%d-%H%M%S).json
    if cp "$LEDFX_DIR/config.json" "$copy"; then
      whiptail --msgbox "Your configuration file was copied to $copy" "${r}" "${c}"
    else
      whiptail --msgbox "Your configuration file could NOT be copied to $copy" "${r}" "${c}"
    fi
    menu
  }

  uninstall-ledfx () {
    echo "Removing LedFx"
    if ! remove-service; then
      echo "LedFx was NOT removed. The reason is above."
      return 1
    fi
    remove-program
    rm -rf "${FORMER_PROGRAM:?}"
    if whiptail --defaultno --yesno "LedFx is removed. Delete your settings too, with everything in $LEDFX_DIR: your devices, scenes, presets and pictures? This can't be undone." --yes-button "Delete" --no-button "Keep" "${r}" "${c}"; then
      rm -rf "${LEDFX_DIR:?}"
    else
      echo "Your settings are still in $LEDFX_DIR"
    fi
    echo "LedFx uninstalled. Sorry to see you go :("
  }

  menu () {
    # A small system can be without it, and then there is nothing to choose from.
    if command -v apt-get > /dev/null && ! command -v whiptail > /dev/null; then
      sudo apt-get update
      if ! sudo apt-get install -y whiptail; then
        echo "This script needs whiptail for its questions. Nothing was changed."
        return 1
      fi
    fi
    if [ -f "$LEDFX_DIR/config.json" ] && [ -d "$LEDFX_DIR/bin" ]; then

    INSTALLOPTION=$(
    whiptail --title "LedFx Installer" --menu "Prior Installation Detected. Your settings are kept, unless you choose otherwise." "${r}" "${c}" 6 \
    "Update" "Update LedFx." \
    "Fresh Install" "Reinstall, and start without your settings." \
    "Uninstall" "Removes LedFx. Asks about your settings." \
    "Repair" "Reinstall LedFx and its service."\
    "Backup Config" "Copy your configuration to your home folder." \
    "Delete Config" "Start with a new configuration." 3>&2 2>&1 1>&3
    )

    if [ "$INSTALLOPTION" = "Update" ]; then
      update-ledfx
    elif [ "$INSTALLOPTION" = "Fresh Install" ]; then
      fresh-install
    elif [ "$INSTALLOPTION" = "Uninstall" ]; then
      uninstall-ledfx
    elif [ "$INSTALLOPTION" = "Repair" ]; then
      install-ledfx
    elif [ "$INSTALLOPTION" = "Backup Config" ]; then
      backup-config
    elif [ "$INSTALLOPTION" = "Delete Config" ]; then
      delete-config
    else
      echo "Nothing was changed."
    fi

    else
    install-ledfx
    fi
    }
  if ! right-folder; then
    echo "Nothing was changed."
    exit 1
  fi
  menu
