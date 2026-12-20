# Grim — 29-Department Control Directory 💀🧠

Master spec: text-only, structured tools, machine-readable
state, verify results, no screenshot/vision reasoning.
Native API > AT-SPI > input simulation. Destructive/root
actions follow the normal gate with exact target (Once asks
once, Session/Full/Autonomous direct; only shutdown/restart/pay
always confirm). Passwords are
never typed or stored.

**29 departments · 439 capabilities** — Tested 27 · Implemented 174 · Partial 172 · Missing 65 · Unsupported 1

Status: Tested = verified live on Mirza's Zorin; Implemented = code + unit/mock tests, not live-proven; Partial = some ops / manual-only for safety, or a dedicated voice tool with an informational department route; Missing = not built (route `none`, missing/manual); Unsupported = API/hardware limit.

## OS — Operating System Core

| ID | Capability | Status | Route | Note |
|---|---|---|---|---|
| OS-01 | OS Information | Implemented | `os_core:os_info` | — |
| OS-02 | Kernel Management | Partial | `os_core:kernel_info` | — |
| OS-03 | Boot Management | Partial | `os_core:boot_info` | — |
| OS-04 | UEFI / BIOS | Partial | `os_core:uefi_info` | — |
| OS-05 | Init System | Implemented | `os_core:systemd_units` | — |
| OS-06 | Service Manager | Implemented | `os_core:service_status` | — |
| OS-07 | Process Manager | Implemented | `os_core:process_list` | — |
| OS-08 | Resource Manager | Implemented | `os_core:resource_status` | — |
| OS-09 | Scheduling | Implemented | `os_core:timers_list` | — |
| OS-10 | Environment Manager | Partial | `os_core:env_info` | — |
| OS-11 | User Sessions | Implemented | `os_core:session_list` | — |
| OS-12 | System Logs | Implemented | `os_core:log_tail` | — |
| OS-13 | System Health | Implemented | `os_core:health_status` | — |
| OS-14 | Power Management | Tested | `sys:power_mode` | — |
| OS-15 | System Configuration | Partial | `os_core:locale_info` | — |

## GUI — Desktop Environment and GUI

| ID | Capability | Status | Route | Note |
|---|---|---|---|---|
| GUI-01 | Desktop Manager | Tested | `desk:snapshot` | — |
| GUI-02 | Window Manager | Tested | `desk:close` | — |
| GUI-03 | Window Enumeration | Tested | `desk:windows` | — |
| GUI-04 | Workspace Manager | Implemented | `sys:workspace` | — |
| GUI-05 | Panel / Taskbar | Partial | `monitor_custom:dock_info` | — |
| GUI-06 | Dock | Partial | `monitor_custom:dock_info` | — |
| GUI-07 | Application Menu | Implemented | `desk:open_menu` | — |
| GUI-08 | Desktop Icons | Partial | `file:list` | — |
| GUI-09 | Notification Center | Partial | `small_controls:notifications_list` | — |
| GUI-10 | Quick Settings | Tested | `sys:settings` | — |
| GUI-11 | Display Server | Implemented | `os_core:os_info` | — |
| GUI-12 | Accessibility Tree | Tested | `desk:snapshot` | — |
| GUI-13 | Dialog Manager | Partial | `desk:save_dialog` | — |
| GUI-14 | Clipboard | Tested | `desk:clipboard_get` | — |
| GUI-15 | Input Manager | Implemented | `input_hands:backend_status` | — |
| GUI-16 | Desktop Appearance | Implemented | `sys:theme` | — |
| GUI-17 | Animations | Implemented | `monitor_custom:animation_toggle` | — |
| GUI-18 | Screensaver / Lock | Partial | `small_controls:lock_timer` | — |
| GUI-19 | Desktop Extensions | Missing | `none` | missing/manual: no Grim route; do it manually or via another tool |
| GUI-20 | Display Configuration | Implemented | `system_api:mutter_display` | — |

## INPUT — Keyboard, Mouse and Input Control

| ID | Capability | Status | Route | Note |
|---|---|---|---|---|
| INPUT-01 | Keyboard | Implemented | `input_hands:key_combo` | — |
| INPUT-02 | Mouse | Implemented | `input_hands:click` | — |
| INPUT-03 | Drag and Drop | Implemented | `input_hands:drag` | — |
| INPUT-04 | Scrolling | Tested | `input_hands:scroll` | — |
| INPUT-05 | Pointer Management | Implemented | `input_hands:active_window` | — |
| INPUT-06 | Keyboard State | Implemented | `small_controls:lock_state` | — |
| INPUT-07 | Touchpad | Implemented | `system_api:xinput_list` | — |
| INPUT-08 | Touchscreen | Partial | `system_api:xinput_list` | — |
| INPUT-09 | Virtual Input | Implemented | `input_hands:backend_status` | — |
| INPUT-10 | Input Remapping | Partial | `monitor_custom:shortcut_list` | — |
| INPUT-11 | Clipboard Integration | Implemented | `small_controls:clipboard_history` | — |
| INPUT-12 | Input Verification | Implemented | `input_hands:active_window` | — |

## FS — Filesystem and Storage

| ID | Capability | Status | Route | Note |
|---|---|---|---|---|
| FS-01 | File Manager | Tested | `file:open` | — |
| FS-02 | File Operations | Tested | `file:copy` | — |
| FS-03 | Directory Management | Tested | `file:mkdir` | — |
| FS-04 | File Search | Implemented | `file:find` | — |
| FS-05 | File Permissions | Missing | `none` | missing/manual: no Grim route; do it manually or via another tool |
| FS-06 | Ownership | Missing | `none` | missing/manual: no Grim route; do it manually or via another tool |
| FS-07 | Filesystem | Implemented | `system_api:udisks_list` | — |
| FS-08 | Mount Manager | Implemented | `system_api:udisks_mount` | — |
| FS-09 | Disk Management | Partial | `system_api:udisks_list` | — |
| FS-10 | Disk Health | Implemented | `system_api:udisks_smart` | — |
| FS-11 | Storage Monitoring | Implemented | `file:counts` | — |
| FS-12 | External Storage | Implemented | `system_api:udisks_list` | — |
| FS-13 | Archive Management | Tested | `file:zip_make` | — |
| FS-14 | Trash Management | Tested | `file:list` | — |
| FS-15 | Symbolic Links | Missing | `none` | missing/manual: no Grim route; do it manually or via another tool |
| FS-16 | File Metadata | Tested | `file:info` | — |
| FS-17 | Encryption | Partial | `security:luks_info` | — |
| FS-18 | Backup | Implemented | `remote_recovery:backup_home` | — |
| FS-19 | File Watcher | Partial | `small_controls:file_watch_list` | — |
| FS-20 | File Integrity | Implemented | `installer_ipc:iso_verify` | — |

## APP — Applications and Software Management

| ID | Capability | Status | Route | Note |
|---|---|---|---|---|
| APP-01 | Application Discovery | Implemented | `sys:search_apps` | — |
| APP-02 | Application Launcher | Tested | `desk:launch` | — |
| APP-03 | Application Installation | Implemented | `system_api:package_install` | needs grim-helper installed once (./scripts/install-helper.sh); apt-install verb exists in the helper |
| APP-04 | Application Removal | Implemented | `system_api:package_remove` | needs grim-helper installed once (./scripts/install-helper.sh); apt-remove verb exists in the helper |
| APP-05 | Application Updates | Implemented | `system_api:package_updates` | — |
| APP-06 | APT Manager | Partial | `system_api:package_updates` | — |
| APP-07 | DPKG Manager | Missing | `none` | missing/manual: no Grim route; do it manually or via another tool |
| APP-08 | Flatpak Manager | Missing | `none` | missing/manual: no Grim route; do it manually or via another tool |
| APP-09 | Snap Manager | Missing | `none` | missing/manual: no Grim route; do it manually or via another tool |
| APP-10 | App Permissions | Partial | `system_api:portal_settings` | — |
| APP-11 | Default Applications | Missing | `none` | missing/manual: no Grim route; do it manually or via another tool |
| APP-12 | File Associations | Missing | `none` | missing/manual: no Grim route; do it manually or via another tool |
| APP-13 | Repository Manager | Missing | `none` | missing/manual: no Grim route; do it manually or via another tool |
| APP-14 | Package Integrity | Partial | `system_api:package_held` | — |
| APP-15 | Application Configuration | Missing | `none` | missing/manual: no Grim route; do it manually or via another tool |

## NET — Network and Internet

| ID | Capability | Status | Route | Note |
|---|---|---|---|---|
| NET-01 | Network Manager | Implemented | `network:net_status` | — |
| NET-02 | Wi-Fi | Implemented | `network:wifi_scan` | — |
| NET-03 | Ethernet | Implemented | `network:ethernet_status` | — |
| NET-04 | IP Management | Partial | `network:ip_info` | — |
| NET-05 | DNS Manager | Partial | `network:dns_info` | — |
| NET-06 | Gateway Management | Implemented | `network:route_info` | — |
| NET-07 | Routing | Partial | `network:route_info` | — |
| NET-08 | Firewall | Partial | `network:firewall_status` | Partial: plain ufw read may work unprivileged, but grim-helper has no ufw-status/ufw-allow/ufw-deny verb, so rule changes are manual (sudo ufw ...) |
| NET-09 | VPN | Partial | `network:vpn_list` | — |
| NET-10 | Proxy | Partial | `network:proxy_info` | — |
| NET-11 | Connectivity | Implemented | `network:ping` | — |
| NET-12 | Bandwidth Monitoring | Partial | `network:bandwidth_info` | — |
| NET-13 | Network Diagnostics | Implemented | `network:traceroute` | — |
| NET-14 | Network Interfaces | Implemented | `network:interfaces` | — |
| NET-15 | Network Sharing | Partial | `network:hotspot_status` | — |
| NET-16 | Network Services | Partial | `network:ssh_status` | — |
| NET-17 | MAC Management | Implemented | `network:mac_info` | — |
| NET-18 | Network Security | Implemented | `network:ports_list` | — |
| NET-19 | Remote Connections | Partial | `remote_recovery:ssh_test` | — |
| NET-20 | Connection Monitoring | Partial | `network:net_status` | — |

## HW — Hardware and Device Management

| ID | Capability | Status | Route | Note |
|---|---|---|---|---|
| HW-01 | Hardware Discovery | Implemented | `hardware:hw_summary` | — |
| HW-02 | CPU | Implemented | `hardware:cpu_info` | — |
| HW-03 | GPU | Implemented | `hardware:gpu_info` | — |
| HW-04 | RAM | Implemented | `hardware:ram_info` | — |
| HW-05 | Motherboard | Partial | `hardware:board_info` | — |
| HW-06 | BIOS / UEFI | Partial | `hardware:firmware_info` | — |
| HW-07 | PCI Devices | Implemented | `hardware:pci_list` | — |
| HW-08 | USB Devices | Implemented | `hardware:usb_list` | — |
| HW-09 | Storage Devices | Implemented | `hardware:storage_list` | — |
| HW-10 | Audio Hardware | Implemented | `hardware:audio_hw` | — |
| HW-11 | Camera | Implemented | `hardware:camera_list` | — |
| HW-12 | Microphone | Implemented | `hardware:mic_list` | — |
| HW-13 | Display Hardware | Implemented | `hardware:display_hw` | — |
| HW-14 | Keyboard | Implemented | `hardware:input_hw` | — |
| HW-15 | Mouse | Implemented | `hardware:input_hw` | — |
| HW-16 | Touchpad | Implemented | `hardware:input_hw` | — |
| HW-17 | Fingerprint Reader | Implemented | `hardware:fingerprint_status` | — |
| HW-18 | Battery | Implemented | `hardware:battery_info` | — |
| HW-19 | Thermal Management | Implemented | `hardware:thermal_info` | — |
| HW-20 | Sensors | Implemented | `hardware:sensors_info` | — |
| HW-21 | Device Drivers | Partial | `hardware:driver_list` | — |
| HW-22 | Firmware Updates | Implemented | `hardware:firmware_updates` | — |
| HW-23 | Power Devices | Implemented | `hardware:power_devices` | — |
| HW-24 | Peripheral Management | Partial | `hardware:peripherals` | — |

## AUD — Audio and Voice

| ID | Capability | Status | Route | Note |
|---|---|---|---|---|
| AUD-01 | Audio Server | Implemented | `audio_bt:audio_status` | — |
| AUD-02 | Output Devices | Implemented | `audio_bt:sinks_list` | — |
| AUD-03 | Input Devices | Implemented | `audio_bt:sources_list` | — |
| AUD-04 | Volume Control | Tested | `desk:volume` | — |
| AUD-05 | Audio Routing | Implemented | `audio_bt:audio_route` | — |
| AUD-06 | Microphone Control | Implemented | `audio_bt:mic_mute` | — |
| AUD-07 | Bluetooth Audio | Partial | `audio_bt:bt_devices` | — |
| AUD-08 | Audio Sessions | Implemented | `audio_bt:app_volume_list` | — |
| AUD-09 | Application Audio | Implemented | `audio_bt:app_volume_set` | — |
| AUD-10 | Audio Diagnostics | Partial | `audio_bt:audio_test_info` | — |
| AUD-11 | Recording | Partial | `sys:record_audio` | — |
| AUD-12 | Voice Integration | Partial | `core:voice` | informational route only; use the live voice session itself |

## BT — Bluetooth and Wireless Peripherals

| ID | Capability | Status | Route | Note |
|---|---|---|---|---|
| BT-01 | Bluetooth Adapter | Implemented | `audio_bt:bt_status` | — |
| BT-02 | Device Discovery | Implemented | `audio_bt:bt_scan` | — |
| BT-03 | Pairing | Implemented | `audio_bt:bt_pair` | — |
| BT-04 | Connection Management | Implemented | `audio_bt:bt_connect` | — |
| BT-05 | Device Profiles | Partial | `audio_bt:bt_devices` | — |
| BT-06 | Bluetooth Audio | Partial | `audio_bt:bt_devices` | — |
| BT-07 | Bluetooth Input | Partial | `audio_bt:bt_devices` | — |
| BT-08 | Device Trust | Implemented | `audio_bt:bt_trust` | — |
| BT-09 | Transfer | Missing | `none` | missing/manual: no Grim route; do it manually or via another tool |
| BT-10 | Diagnostics | Partial | `audio_bt:bt_status` | — |

## SEC — Security and Permissions

| ID | Capability | Status | Route | Note |
|---|---|---|---|---|
| SEC-01 | User Authentication | Partial | `security:security_status` | — |
| SEC-02 | sudo Management | Partial | `core:helper` | grim-helper verbs are only apt-update, apt-install, apt-remove, install-deb; no service, firewall, hostname or bootable-USB verb exists |
| SEC-03 | Polkit | Partial | `security:polkit_info` | — |
| SEC-04 | File Security | Partial | `security:users_list` | — |
| SEC-05 | User Groups | Implemented | `security:groups_list` | — |
| SEC-06 | Firewall Security | Partial | `security:firewall_status_ref` | Partial: reference read only; grim-helper has no ufw verb, firewall changes are manual (sudo ufw ...) |
| SEC-07 | SSH Security | Partial | `security:ssh_keys_list` | — |
| SEC-08 | Disk Encryption | Partial | `security:luks_info` | — |
| SEC-09 | Secure Boot | Implemented | `security:secureboot_status` | — |
| SEC-10 | AppArmor | Implemented | `security:apparmor_status` | — |
| SEC-11 | Security Auditing | Partial | `security:audit_recent` | — |
| SEC-12 | Malware Scanning | Missing | `none` | missing/manual: no Grim route; do it manually or via another tool |
| SEC-13 | Package Verification | Partial | `system_api:package_held` | — |
| SEC-14 | Secret Management | Partial | `security:keyring_status` | — |
| SEC-15 | Privacy Controls | Implemented | `security:privacy_status` | — |
| SEC-16 | Session Security | Partial | `security:session_security` | — |
| SEC-17 | Security Updates | Implemented | `security:security_updates` | — |
| SEC-18 | Access Control | Implemented | `core:permissions` | — |

## PWR — Power and Battery Management

| ID | Capability | Status | Route | Note |
|---|---|---|---|---|
| PWR-01 | Power Profiles | Tested | `sys:power_mode` | — |
| PWR-02 | Battery Monitoring | Implemented | `sys:battery` | — |
| PWR-03 | Charging | Partial | `hardware:battery_info` | — |
| PWR-04 | Suspend | Partial | `core:suspend` | department route never suspends; say 'suspend' to use the dedicated normal-gate power path |
| PWR-05 | Hibernate | Missing | `none` | missing/manual: no Grim route; do it manually or via another tool |
| PWR-06 | Shutdown | Partial | `core:shutdown` | department route never shuts down; say 'shut down' to use the dedicated always-confirm power path |
| PWR-07 | Restart | Partial | `core:restart` | department route never restarts; say 'restart' to use the dedicated always-confirm power path |
| PWR-08 | Lid Management | Missing | `none` | missing/manual: no Grim route; do it manually or via another tool |
| PWR-09 | Idle Management | Implemented | `small_controls:idle_timer` | — |
| PWR-10 | Screen Power | Partial | `small_controls:lock_timer` | — |
| PWR-11 | CPU Power | Partial | `sys:power_mode` | — |
| PWR-12 | Thermal Protection | Partial | `hardware:thermal_info` | — |

## DSP — Display and Graphics

| ID | Capability | Status | Route | Note |
|---|---|---|---|---|
| DSP-01 | Monitor Discovery | Implemented | `system_api:mutter_display` | — |
| DSP-02 | Resolution | Partial | `sys:display_info` | — |
| DSP-03 | Refresh Rate | Partial | `sys:display_info` | — |
| DSP-04 | Scaling | Partial | `sys:display_info` | — |
| DSP-05 | Multi-Monitor | Partial | `system_api:mutter_display` | — |
| DSP-06 | Orientation | Missing | `none` | missing/manual: no Grim route; do it manually or via another tool |
| DSP-07 | Brightness | Tested | `sys:brightness` | — |
| DSP-08 | Night Light | Tested | `sys:night_light` | — |
| DSP-09 | Color Profiles | Partial | `system_api:colord_list` | — |
| DSP-10 | GPU Rendering | Partial | `hardware:gpu_info` | — |
| DSP-11 | Graphics Drivers | Partial | `hardware:driver_list` | — |
| DSP-12 | Screen Recording | Partial | `sys:record_screen` | — |
| DSP-13 | Screen Sharing | Missing | `none` | missing/manual: no Grim route; do it manually or via another tool |
| DSP-14 | Compositor | Partial | `system_api:mutter_workspaces` | — |
| DSP-15 | Display Events | Partial | `system_api:mutter_display` | — |

## PRN — Printers, Scanners and Imaging

| ID | Capability | Status | Route | Note |
|---|---|---|---|---|
| PRN-01 | Printer Discovery | Implemented | `system_api:cups_list` | — |
| PRN-02 | Printer Installation | Missing | `none` | missing/manual: no Grim route; do it manually or via another tool |
| PRN-03 | Print Queue | Implemented | `system_api:cups_jobs` | — |
| PRN-04 | Printing | Missing | `none` | missing/manual: no Grim route; do it manually or via another tool |
| PRN-05 | Printer Configuration | Partial | `system_api:cups_default` | — |
| PRN-06 | CUPS | Partial | `system_api:cups_list` | — |
| PRN-07 | Scanner Discovery | Missing | `none` | missing/manual: no Grim route; do it manually or via another tool |
| PRN-08 | Scanning | Missing | `none` | missing/manual: no Grim route; do it manually or via another tool |
| PRN-09 | Image Acquisition | Missing | `none` | missing/manual: no Grim route; do it manually or via another tool |
| PRN-10 | Device Diagnostics | Partial | `system_api:cups_list` | — |

## USR — User, Accounts and Identity

| ID | Capability | Status | Route | Note |
|---|---|---|---|---|
| USR-01 | User Accounts | Partial | `security:users_list` | — |
| USR-02 | User Profiles | Implemented | `system_api:account_info` | — |
| USR-03 | Password Management | Partial | `security:password_change` | — |
| USR-04 | Groups | Partial | `security:groups_list` | — |
| USR-05 | Permissions | Partial | `security:groups_list` | — |
| USR-06 | Login Management | Partial | `os_core:session_list` | — |
| USR-07 | Autologin | Missing | `none` | missing/manual: no Grim route; do it manually or via another tool |
| USR-08 | Home Directories | Implemented | `file:list` | — |
| USR-09 | Environment | Partial | `os_core:env_info` | — |
| USR-10 | Locale | Partial | `os_core:locale_info` | — |
| USR-11 | Timezone | Implemented | `os_core:timezone_info` | — |
| USR-12 | Accounts Integration | Missing | `none` | missing/manual: no Grim route; do it manually or via another tool |

## ZOR — GNOME and Zorin-Specific Services

| ID | Capability | Status | Route | Note |
|---|---|---|---|---|
| ZOR-01 | Zorin Appearance | Tested | `sys:zorin_appearance` | — |
| ZOR-02 | Zorin Software | Missing | `none` | missing/manual: no Grim route; do it manually or via another tool |
| ZOR-03 | Zorin Connect | Missing | `none` | missing/manual: no Grim route; do it manually or via another tool |
| ZOR-04 | Zorin Desktop Layouts | Partial | `monitor_custom:layout_info` | — |
| ZOR-05 | GNOME Shell | Partial | `system_api:mutter_workspaces` | — |
| ZOR-06 | GNOME Settings | Tested | `sys:settings` | — |
| ZOR-07 | GNOME Extensions | Missing | `none` | missing/manual: no Grim route; do it manually or via another tool |
| ZOR-08 | GNOME Keyring | Partial | `security:keyring_status` | — |
| ZOR-09 | GNOME Files | Tested | `file:open` | — |
| ZOR-10 | GNOME Terminal | Implemented | `desk:launch` | — |
| ZOR-11 | GNOME Search | Partial | `sys:search_apps` | — |
| ZOR-12 | GNOME Notifications | Partial | `small_controls:notifications_list` | — |
| ZOR-13 | Desktop Portals | Implemented | `installer_ipc:portal_info` | — |
| ZOR-14 | GSettings | Implemented | `monitor_custom:custom_status` | — |
| ZOR-15 | GIO | Partial | `file:list` | — |

## WEB — Web Browser and Internet Applications

| ID | Capability | Status | Route | Note |
|---|---|---|---|---|
| WEB-01 | Browser Discovery | Partial | `browser:status` | — |
| WEB-02 | Browser Launch | Tested | `desk:launch` | — |
| WEB-03 | Tab Management | Tested | `browser:new_tab` | — |
| WEB-04 | Navigation | Implemented | `browser:open` | — |
| WEB-05 | DOM Automation | Implemented | `browser:snapshot` | — |
| WEB-06 | Accessibility Automation | Implemented | `browser:snapshot` | — |
| WEB-07 | Form Automation | Implemented | `browser:fill` | — |
| WEB-08 | Download Management | Partial | `browser:download` | downloads auto-save to ~/grim-downloads when a page starts one; this route only reports the last download, it does not start one |
| WEB-09 | Upload Management | Partial | `browser:upload` | — |
| WEB-10 | Cookies | Missing | `none` | missing/manual: no Grim route; do it manually or via another tool |
| WEB-11 | Browser Profiles | Partial | `browser:status` | — |
| WEB-12 | Extensions | Missing | `none` | missing/manual: no Grim route; do it manually or via another tool |
| WEB-13 | Bookmarks | Missing | `none` | missing/manual: no Grim route; do it manually or via another tool |
| WEB-14 | Browser History | Missing | `none` | missing/manual: no Grim route; do it manually or via another tool |
| WEB-15 | Browser Security | Partial | `browser:status` | — |
| WEB-16 | Web Applications | Missing | `none` | missing/manual: no Grim route; do it manually or via another tool |
| WEB-17 | Browser DevTools | Missing | `none` | missing/manual: no Grim route; do it manually or via another tool |
| WEB-18 | Browser Sessions | Partial | `browser:status` | — |
| WEB-19 | Media Controls | Implemented | `browser:yt_pause` | — |
| WEB-20 | Browser Verification | Implemented | `browser:snapshot` | — |

## DEV — Development and Programming Environment

| ID | Capability | Status | Route | Note |
|---|---|---|---|---|
| DEV-01 | IDE Management | Partial | `dev:dev_versions` | — |
| DEV-02 | Code Editing | Implemented | `file:write` | — |
| DEV-03 | Project Management | Partial | `dev:project_info` | — |
| DEV-04 | Terminal | Partial | `core:shell` | informational route only; use the shell_task voice tool |
| DEV-05 | Python | Implemented | `dev:python_info` | — |
| DEV-06 | C / C++ | Implemented | `dev:gcc_info` | — |
| DEV-07 | Rust | Implemented | `dev:rust_info` | — |
| DEV-08 | JavaScript | Implemented | `dev:node_info` | — |
| DEV-09 | Java | Implemented | `dev:java_info` | — |
| DEV-10 | Go | Implemented | `dev:go_info` | — |
| DEV-11 | Git | Implemented | `dev:git_status` | — |
| DEV-12 | GitHub | Missing | `none` | missing/manual: no Grim route; do it manually or via another tool |
| DEV-13 | Debugging | Missing | `none` | missing/manual: no Grim route; do it manually or via another tool |
| DEV-14 | Testing | Implemented | `dev:test_run` | — |
| DEV-15 | Build Systems | Implemented | `dev:build_run` | — |
| DEV-16 | Dependency Management | Partial | `dev:project_info` | — |
| DEV-17 | IDE Extensions | Missing | `none` | missing/manual: no Grim route; do it manually or via another tool |
| DEV-18 | LSP | Missing | `none` | missing/manual: no Grim route; do it manually or via another tool |
| DEV-19 | Code Quality | Missing | `none` | missing/manual: no Grim route; do it manually or via another tool |
| DEV-20 | Documentation | Partial | `file:write` | — |
| DEV-21 | API Development | Missing | `none` | missing/manual: no Grim route; do it manually or via another tool |
| DEV-22 | Database Development | Partial | `data:db_clients` | — |
| DEV-23 | Debug Logs | Implemented | `os_core:log_tail` | — |
| DEV-24 | Deployment | Missing | `none` | missing/manual: no Grim route; do it manually or via another tool |
| DEV-25 | Project Verification | Partial | `dev:test_run` | — |

## VM — Containers and Virtualization

| ID | Capability | Status | Route | Note |
|---|---|---|---|---|
| VM-01 | VirtualBox | Missing | `none` | missing/manual: no Grim route; do it manually or via another tool |
| VM-02 | QEMU | Partial | `dev:virsh_list` | — |
| VM-03 | KVM | Partial | `dev:virsh_list` | — |
| VM-04 | libvirt | Implemented | `dev:virsh_list` | — |
| VM-05 | Docker | Implemented | `dev:docker_list` | — |
| VM-06 | Podman | Implemented | `dev:podman_list` | — |
| VM-07 | Docker Compose | Partial | `dev:compose_list` | — |
| VM-08 | Container Networks | Partial | `dev:docker_list` | — |
| VM-09 | Container Storage | Partial | `dev:docker_list` | — |
| VM-10 | Container Logs | Missing | `none` | missing/manual: no Grim route; do it manually or via another tool |
| VM-11 | Container Security | Missing | `none` | missing/manual: no Grim route; do it manually or via another tool |
| VM-12 | VM Networking | Missing | `none` | missing/manual: no Grim route; do it manually or via another tool |
| VM-13 | VM Storage | Missing | `none` | missing/manual: no Grim route; do it manually or via another tool |
| VM-14 | VM Snapshots | Missing | `none` | missing/manual: no Grim route; do it manually or via another tool |
| VM-15 | Resource Allocation | Missing | `none` | missing/manual: no Grim route; do it manually or via another tool |

## DB — Database and Data Management

| ID | Capability | Status | Route | Note |
|---|---|---|---|---|
| DB-01 | SQLite | Implemented | `data:sqlite_tables` | — |
| DB-02 | PostgreSQL | Partial | `data:db_clients` | — |
| DB-03 | MySQL / MariaDB | Partial | `data:db_clients` | — |
| DB-04 | Redis | Partial | `data:db_clients` | — |
| DB-05 | MongoDB | Partial | `data:db_clients` | — |
| DB-06 | Database Connections | Partial | `data:db_clients` | — |
| DB-07 | Database Backup | Implemented | `data:db_backup` | — |
| DB-08 | Database Restore | Missing | `none` | missing/manual: no Grim route; do it manually or via another tool |
| DB-09 | Database Monitoring | Partial | `data:db_clients` | — |
| DB-10 | Data Migration | Partial | `data:csv_to_json` | — |
| DB-11 | Database Security | Partial | `data:sqlite_query` | — |
| DB-12 | Data Import / Export | Implemented | `data:csv_to_json` | — |

## PRO — Productivity and Office

| ID | Capability | Status | Route | Note |
|---|---|---|---|---|
| PRO-01 | Document Management | Partial | `productivity_media:doc_info` | — |
| PRO-02 | Spreadsheet Management | Partial | `productivity_media:office_list` | — |
| PRO-03 | Presentation Management | Partial | `productivity_media:office_list` | — |
| PRO-04 | PDF Management | Implemented | `productivity_media:pdf_info` | — |
| PRO-05 | Calendar | Implemented | `productivity_media:calendar_list` | — |
| PRO-06 | Notes | Implemented | `productivity_media:notes_list` | — |
| PRO-07 | Task Management | Implemented | `productivity_media:tasks_list` | — |
| PRO-08 | Email | Missing | `none` | missing/manual: no Grim route; do it manually or via another tool |
| PRO-09 | Contacts | Missing | `none` | missing/manual: no Grim route; do it manually or via another tool |
| PRO-10 | File Conversion | Partial | `core:convert` | informational route only; use the convert_file voice tool |
| PRO-11 | Printing | Partial | `system_api:cups_list` | — |
| PRO-12 | Search | Implemented | `file:find` | — |

## MED — Multimedia and Creative Applications

| ID | Capability | Status | Route | Note |
|---|---|---|---|---|
| MED-01 | Video Player | Tested | `desk:launch` | — |
| MED-02 | Music Player | Implemented | `desk:media` | — |
| MED-03 | Video Editing | Missing | `none` | missing/manual: no Grim route; do it manually or via another tool |
| MED-04 | Audio Editing | Missing | `none` | missing/manual: no Grim route; do it manually or via another tool |
| MED-05 | Image Editing | Partial | `core:convert` | informational route only; use the convert_file voice tool |
| MED-06 | Graphics Design | Missing | `none` | missing/manual: no Grim route; do it manually or via another tool |
| MED-07 | 3D Applications | Missing | `none` | missing/manual: no Grim route; do it manually or via another tool |
| MED-08 | Screen Recording | Partial | `sys:record_screen` | — |
| MED-09 | Screenshot Utility | Partial | `sys:screenshot` | — |
| MED-10 | Media Conversion | Partial | `core:convert` | informational route only; use the convert_file voice tool |
| MED-11 | Media Metadata | Implemented | `productivity_media:media_metadata` | — |
| MED-12 | Streaming | Missing | `none` | missing/manual: no Grim route; do it manually or via another tool |
| MED-13 | Webcam Applications | Partial | `hardware:camera_list` | — |
| MED-14 | Media Library | Partial | `productivity_media:playlist_list` | — |

## ACC — Accessibility and Semantic Understanding

| ID | Capability | Status | Route | Note |
|---|---|---|---|---|
| ACC-01 | AT-SPI Registry | Implemented | `desk:atspi_health` | — |
| ACC-02 | Accessibility Tree | Tested | `desk:snapshot` | — |
| ACC-03 | Accessible Names | Tested | `desk:snapshot` | — |
| ACC-04 | Accessible Roles | Implemented | `desk:snapshot` | — |
| ACC-05 | Accessible States | Partial | `desk:snapshot` | — |
| ACC-06 | Accessible Actions | Implemented | `input_hands:click_name` | — |
| ACC-07 | Text Interface | Partial | `desk:snapshot` | — |
| ACC-08 | Component Interface | Implemented | `desk:snapshot` | — |
| ACC-09 | Selection Interface | Partial | `small_controls:text_select_all` | — |
| ACC-10 | Focus Events | Partial | `input_hands:active_window` | — |
| ACC-11 | Window Events | Partial | `desk:windows` | — |
| ACC-12 | Object Events | Partial | `desk:snapshot` | — |
| ACC-13 | Accessibility Coverage | Implemented | `desk:atspi_health` | — |
| ACC-14 | Semantic Element Search | Implemented | `input_hands:click_name` | — |
| ACC-15 | Semantic Interaction | Implemented | `input_hands:click_name` | — |
| ACC-16 | Accessibility Verification | Implemented | `desk:snapshot` | — |

## AG — Desktop Automation and Agent Runtime

| ID | Capability | Status | Route | Note |
|---|---|---|---|---|
| AG-01 | Agent Runtime | Implemented | `core:harness_status` | — |
| AG-02 | LLM Interface | Partial | `core:voice` | informational route only; use the live voice session itself |
| AG-03 | Tool Registry | Implemented | `core:harness_status` | — |
| AG-04 | Tool Execution | Implemented | `core:harness_status` | — |
| AG-05 | Task Planner | Partial | `core:plan` | informational route only; use the plan_task voice tool |
| AG-06 | Task Scheduler | Partial | `core:reminder` | informational route only; use the reminder voice tool |
| AG-07 | Multi-Agent Coordination | Missing | `none` | missing/manual: no Grim route; do it manually or via another tool |
| AG-08 | Memory Manager | Partial | `core:memory` | informational route only; use the recall_memory voice tool |
| AG-09 | State Manager | Implemented | `core:harness_status` | — |
| AG-10 | Event Listener | Partial | `small_controls:trigger_list` | — |
| AG-11 | Action Verifier | Partial | `core:auto_test` | informational route only; use the auto_test voice tool |
| AG-12 | Error Recovery | Implemented | `core:harness_status` | — |
| AG-13 | Context Manager | Partial | `core:memory` | informational route only; use the recall_memory voice tool |
| AG-14 | Permission Manager | Implemented | `core:permissions` | — |
| AG-15 | Execution History | Partial | `core:diary` | informational route only; use the diary_today/diary_search voice tools |
| AG-16 | Undo Manager | Partial | `core:undo` | informational route only; use the undo_last voice tool |
| AG-17 | Background Agent | Partial | `small_controls:trigger_list` | — |
| AG-18 | Voice Interface | Partial | `core:voice` | informational route only; use the live voice session itself |
| AG-19 | Agent Health | Implemented | `core:harness_status` | — |
| AG-20 | Self-Diagnostics | Partial | `core:auto_test` | informational route only; use the auto_test voice tool |

## REM — Remote Access and Device Integration

| ID | Capability | Status | Route | Note |
|---|---|---|---|---|
| REM-01 | SSH Client | Partial | `remote_recovery:ssh_test` | — |
| REM-02 | SSH Server | Partial | `network:ssh_status` | — |
| REM-03 | SFTP | Partial | `remote_recovery:sftp_list` | — |
| REM-04 | Remote Desktop | Missing | `none` | missing/manual: no Grim route; do it manually or via another tool |
| REM-05 | Zorin Connect | Missing | `none` | missing/manual: no Grim route; do it manually or via another tool |
| REM-06 | File Synchronization | Missing | `none` | missing/manual: no Grim route; do it manually or via another tool |
| REM-07 | Remote Monitoring | Partial | `remote_recovery:remote_status` | — |
| REM-08 | Remote Terminal | Partial | `remote_recovery:ssh_test` | — |
| REM-09 | Remote File Management | Partial | `remote_recovery:sftp_list` | — |
| REM-10 | Connection Security | Partial | `remote_recovery:ssh_hosts` | — |

## REC — System Maintenance and Recovery

| ID | Capability | Status | Route | Note |
|---|---|---|---|---|
| REC-01 | System Updates | Implemented | `remote_recovery:updates_check` | — |
| REC-02 | Kernel Updates | Partial | `remote_recovery:updates_check` | — |
| REC-03 | Driver Updates | Partial | `hardware:firmware_updates` | — |
| REC-04 | Package Repair | Partial | `remote_recovery:package_repair_check` | — |
| REC-05 | Repository Repair | Partial | `remote_recovery:package_repair_check` | — |
| REC-06 | Disk Cleanup | Implemented | `remote_recovery:cleanup_scan` | — |
| REC-07 | Log Cleanup | Partial | `remote_recovery:cleanup_scan` | — |
| REC-08 | Backup | Implemented | `remote_recovery:backup_home` | — |
| REC-09 | Restore | Implemented | `remote_recovery:restore_backup` | — |
| REC-10 | Recovery Mode | Partial | `os_core:boot_info` | — |
| REC-11 | Boot Repair | Partial | `installer_ipc:bootloader_info` | — |
| REC-12 | Filesystem Repair | Missing | `none` | missing/manual: no Grim route; do it manually or via another tool |
| REC-13 | Crash Analysis | Implemented | `remote_recovery:crash_logs` | — |
| REC-14 | Service Recovery | Implemented | `remote_recovery:service_recovery` | — |
| REC-15 | System Diagnostics | Implemented | `remote_recovery:diagnostics_full` | — |

## MON — Monitoring, Observability and Diagnostics

| ID | Capability | Status | Route | Note |
|---|---|---|---|---|
| MON-01 | CPU Monitoring | Implemented | `monitor_custom:monitor_snapshot` | — |
| MON-02 | Memory Monitoring | Implemented | `monitor_custom:monitor_snapshot` | — |
| MON-03 | Disk Monitoring | Implemented | `monitor_custom:monitor_snapshot` | — |
| MON-04 | Network Monitoring | Partial | `network:bandwidth_info` | — |
| MON-05 | Process Monitoring | Implemented | `os_core:process_list` | — |
| MON-06 | Service Monitoring | Implemented | `os_core:health_status` | — |
| MON-07 | Temperature Monitoring | Implemented | `hardware:thermal_info` | — |
| MON-08 | Battery Monitoring | Implemented | `hardware:battery_info` | — |
| MON-09 | Event Monitoring | Partial | `os_core:log_tail` | — |
| MON-10 | Log Analysis | Implemented | `os_core:log_tail` | — |
| MON-11 | Performance Analysis | Partial | `monitor_custom:monitor_snapshot` | — |
| MON-12 | Alert Management | Partial | `monitor_custom:alerts_list` | — |
| MON-13 | Historical Metrics | Implemented | `monitor_custom:metrics_history` | — |
| MON-14 | Agent Monitoring | Implemented | `core:harness_status` | — |
| MON-15 | Failure Detection | Partial | `os_core:health_status` | — |

## CUS — Desktop Customization and Configuration

| ID | Capability | Status | Route | Note |
|---|---|---|---|---|
| CUS-01 | Theme Manager | Implemented | `monitor_custom:theme_set` | — |
| CUS-02 | Icon Manager | Implemented | `monitor_custom:icon_theme_set` | — |
| CUS-03 | Cursor Manager | Implemented | `monitor_custom:cursor_theme_set` | — |
| CUS-04 | Font Manager | Implemented | `monitor_custom:font_set` | — |
| CUS-05 | Wallpaper Manager | Implemented | `sys:wallpaper_list` | — |
| CUS-06 | Layout Manager | Partial | `monitor_custom:layout_info` | — |
| CUS-07 | Panel Configuration | Partial | `monitor_custom:dock_info` | — |
| CUS-08 | Dock Configuration | Partial | `monitor_custom:dock_info` | — |
| CUS-09 | Keyboard Shortcuts | Implemented | `monitor_custom:shortcut_list` | — |
| CUS-10 | Window Behavior | Missing | `none` | missing/manual: no Grim route; do it manually or via another tool |
| CUS-11 | Workspace Configuration | Partial | `system_api:mutter_workspaces` | — |
| CUS-12 | Notification Settings | Implemented | `sys:dnd` | — |
| CUS-13 | Accessibility Settings | Implemented | `sys:settings` | — |
| CUS-14 | Regional Settings | Partial | `os_core:locale_info` | — |
| CUS-15 | Desktop Preferences | Implemented | `monitor_custom:custom_status` | — |

## INS — Installation, Bootable Media and External System

| ID | Capability | Status | Route | Note |
|---|---|---|---|---|
| INS-01 | ISO Management | Partial | `installer_ipc:iso_info` | — |
| INS-02 | USB Preparation | Implemented | `installer_ipc:usb_list` | — |
| INS-03 | Bootable USB | Partial | `installer_ipc:bootable_create` | Partial: target/ISO are validated and the exact manual dd command is given, but grim-helper has no bootable-create verb, so Grim cannot write the USB |
| INS-04 | Partition Management | Partial | `installer_ipc:partition_list` | — |
| INS-05 | Filesystem Formatting | Missing | `none` | missing/manual: no Grim route; do it manually or via another tool |
| INS-06 | ISO Verification | Implemented | `installer_ipc:iso_verify` | — |
| INS-07 | Bootloader Inspection | Implemented | `installer_ipc:bootloader_info` | — |
| INS-08 | Installation Media | Partial | `installer_ipc:usb_list` | — |
| INS-09 | External OS Detection | Implemented | `installer_ipc:external_os_list` | — |
| INS-10 | Installation Diagnostics | Partial | `installer_ipc:usb_list` | — |

## IPC — System Integration and IPC

| ID | Capability | Status | Route | Note |
|---|---|---|---|---|
| IPC-01 | D-Bus | Implemented | `installer_ipc:dbus_services` | — |
| IPC-02 | D-Bus Services | Implemented | `installer_ipc:dbus_services` | — |
| IPC-03 | D-Bus Signals | Missing | `none` | missing/manual: no Grim route; do it manually or via another tool |
| IPC-04 | Desktop Portals | Implemented | `installer_ipc:portal_info` | — |
| IPC-05 | Unix Sockets | Partial | `network:ports_list` | — |
| IPC-06 | Pipes | Missing | `none` | missing/manual: no Grim route; do it manually or via another tool |
| IPC-07 | Shared Memory | Missing | `none` | missing/manual: no Grim route; do it manually or via another tool |
| IPC-08 | Signals | Partial | `os_core:process_list` | — |
| IPC-09 | System Calls | Unsupported | `none` | missing/manual: no Grim route; do it manually or via another tool |
| IPC-10 | API Discovery | Implemented | `installer_ipc:dbus_introspect` | — |

## Voice examples

- “Grim, department status” / “NET department status”
- “OS-01” (system info) · “NET-02 wifi scan” via department_action
- “HW-02” CPU · “AUD-02” speakers · “SEC-10” AppArmor
- Destructive IDs follow the normal gate with exact target (Once asks once, Session/Full/Autonomous direct).
