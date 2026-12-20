"""Grim 29-department master registry 💀🧠

Every capability ID from Mirza's Zorin AI Control Department
Directory (OS-01 .. IPC-10, 439 capabilities, 29 departments)
mapped to a real structured route + honest status:
  Tested      verified live on Mirza's Zorin (diary/auto-test)
  Implemented code exists + unit/mock tested, not live-proven
  Partial     some operations work / manual-only for safety, or
              the capability lives in a dedicated voice tool and
              this route is informational only (note says so)
  Missing     not implemented yet (route "none": missing/manual,
              no Grim route — never labelled Partial)
  Unsupported hardware/API limitation, honest refusal

Rules: native API > AT-SPI > input simulation; no screenshot or
vision reasoning; destructive/root actions always-confirm (caller
gate, see needs_confirm); passwords never typed or stored.
Route forms: "module:action" (hands module action()), "sys:action"
(system_hands), "file:action" (files_hands), "desk:action"
(x11_hands wrapper below), "browser:action", "core:name"
(internal), "none" (Missing/Unsupported, note says why).

Action overrides fail closed: an override may only name another
action in the SAME hands module and must exist in that module's
ACTIONS; sys/file/desk/browser/core/none routes reject any
override that differs from the default instead of silently
ignoring it and running the default. Unknown actions classify
"unavailable", never "normal".
"""
import asyncio
import importlib
import re

# (prefix, department name, "Title|route|status; ...") status T/I/P/M/U
_RAW = [
 ("OS", "Operating System Core",
  "OS Information|os_core:os_info|I;Kernel Management|os_core:kernel_info|P;"
  "Boot Management|os_core:boot_info|P;UEFI / BIOS|os_core:uefi_info|P;"
  "Init System|os_core:systemd_units|I;Service Manager|os_core:service_status|I;"
  "Process Manager|os_core:process_list|I;Resource Manager|os_core:resource_status|I;"
  "Scheduling|os_core:timers_list|I;Environment Manager|os_core:env_info|P;"
  "User Sessions|os_core:session_list|I;System Logs|os_core:log_tail|I;"
  "System Health|os_core:health_status|I;Power Management|sys:power_mode|T;"
  "System Configuration|os_core:locale_info|P"),
 ("GUI", "Desktop Environment and GUI",
  "Desktop Manager|desk:snapshot|T;Window Manager|desk:close|T;"
  "Window Enumeration|desk:windows|T;Workspace Manager|sys:workspace|I;"
  "Panel / Taskbar|monitor_custom:dock_info|P;Dock|monitor_custom:dock_info|P;"
  "Application Menu|desk:open_menu|I;Desktop Icons|file:list|P;"
  "Notification Center|small_controls:notifications_list|P;"
  "Quick Settings|sys:settings|T;Display Server|os_core:os_info|I;"
  "Accessibility Tree|desk:snapshot|T;Dialog Manager|desk:save_dialog|P;"
  "Clipboard|desk:clipboard_get|T;Input Manager|input_hands:backend_status|I;"
  "Desktop Appearance|sys:theme|I;Animations|monitor_custom:animation_toggle|I;"
  "Screensaver / Lock|small_controls:lock_timer|P;"
  "Desktop Extensions|none|M;Display Configuration|system_api:mutter_display|I"),
 ("INPUT", "Keyboard, Mouse and Input Control",
  "Keyboard|input_hands:key_combo|I;Mouse|input_hands:click|I;"
  "Drag and Drop|input_hands:drag|I;Scrolling|input_hands:scroll|T;"
  "Pointer Management|input_hands:active_window|I;"
  "Keyboard State|small_controls:lock_state|I;"
  "Touchpad|system_api:xinput_list|I;Touchscreen|system_api:xinput_list|P;"
  "Virtual Input|input_hands:backend_status|I;"
  "Input Remapping|monitor_custom:shortcut_list|P;"
  "Clipboard Integration|small_controls:clipboard_history|I;"
  "Input Verification|input_hands:active_window|I"),
 ("FS", "Filesystem and Storage",
  "File Manager|file:open|T;File Operations|file:copy|T;"
  "Directory Management|file:mkdir|T;File Search|file:find|I;"
  "File Permissions|none|M;Ownership|none|M;"
  "Filesystem|system_api:udisks_list|I;Mount Manager|system_api:udisks_mount|I;"
  "Disk Management|system_api:udisks_list|P;Disk Health|system_api:udisks_smart|I;"
  "Storage Monitoring|file:counts|I;External Storage|system_api:udisks_list|I;"
  "Archive Management|file:zip_make|T;Trash Management|file:list|T;"
  "Symbolic Links|none|M;File Metadata|file:info|T;"
  "Encryption|security:luks_info|P;Backup|remote_recovery:backup_home|I;"
  "File Watcher|small_controls:file_watch_list|P;"
  "File Integrity|installer_ipc:iso_verify|I"),
 ("APP", "Applications and Software Management",
  "Application Discovery|sys:search_apps|I;Application Launcher|desk:launch|T;"
  "Application Installation|system_api:package_install|I;"
  "Application Removal|system_api:package_remove|I;"
  "Application Updates|system_api:package_updates|I;"
  "APT Manager|system_api:package_updates|P;DPKG Manager|none|M;"
  "Flatpak Manager|none|M;Snap Manager|none|M;"
  "App Permissions|system_api:portal_settings|P;"
  "Default Applications|none|M;File Associations|none|M;"
  "Repository Manager|none|M;Package Integrity|system_api:package_held|P;"
  "Application Configuration|none|M"),
 ("NET", "Network and Internet",
  "Network Manager|network:net_status|I;Wi-Fi|network:wifi_scan|I;"
  "Ethernet|network:ethernet_status|I;IP Management|network:ip_info|P;"
  "DNS Manager|network:dns_info|P;Gateway Management|network:route_info|I;"
  "Routing|network:route_info|P;Firewall|network:firewall_status|P;"
  "VPN|network:vpn_list|P;Proxy|network:proxy_info|P;"
  "Connectivity|network:ping|I;Bandwidth Monitoring|network:bandwidth_info|P;"
  "Network Diagnostics|network:traceroute|I;"
  "Network Interfaces|network:interfaces|I;Network Sharing|network:hotspot_status|P;"
  "Network Services|network:ssh_status|P;MAC Management|network:mac_info|I;"
  "Network Security|network:ports_list|I;Remote Connections|remote_recovery:ssh_test|P;"
  "Connection Monitoring|network:net_status|P"),
 ("HW", "Hardware and Device Management",
  "Hardware Discovery|hardware:hw_summary|I;CPU|hardware:cpu_info|I;"
  "GPU|hardware:gpu_info|I;RAM|hardware:ram_info|I;"
  "Motherboard|hardware:board_info|P;BIOS / UEFI|hardware:firmware_info|P;"
  "PCI Devices|hardware:pci_list|I;USB Devices|hardware:usb_list|I;"
  "Storage Devices|hardware:storage_list|I;Audio Hardware|hardware:audio_hw|I;"
  "Camera|hardware:camera_list|I;Microphone|hardware:mic_list|I;"
  "Display Hardware|hardware:display_hw|I;Keyboard|hardware:input_hw|I;"
  "Mouse|hardware:input_hw|I;Touchpad|hardware:input_hw|I;"
  "Fingerprint Reader|hardware:fingerprint_status|I;"
  "Battery|hardware:battery_info|I;Thermal Management|hardware:thermal_info|I;"
  "Sensors|hardware:sensors_info|I;Device Drivers|hardware:driver_list|P;"
  "Firmware Updates|hardware:firmware_updates|I;"
  "Power Devices|hardware:power_devices|I;Peripheral Management|hardware:peripherals|P"),
 ("AUD", "Audio and Voice",
  "Audio Server|audio_bt:audio_status|I;Output Devices|audio_bt:sinks_list|I;"
  "Input Devices|audio_bt:sources_list|I;Volume Control|desk:volume|T;"
  "Audio Routing|audio_bt:audio_route|I;Microphone Control|audio_bt:mic_mute|I;"
  "Bluetooth Audio|audio_bt:bt_devices|P;Audio Sessions|audio_bt:app_volume_list|I;"
  "Application Audio|audio_bt:app_volume_set|I;"
  "Audio Diagnostics|audio_bt:audio_test_info|P;"
  "Recording|sys:record_audio|P;Voice Integration|core:voice|P"),
 ("BT", "Bluetooth and Wireless Peripherals",
  "Bluetooth Adapter|audio_bt:bt_status|I;Device Discovery|audio_bt:bt_scan|I;"
  "Pairing|audio_bt:bt_pair|I;Connection Management|audio_bt:bt_connect|I;"
  "Device Profiles|audio_bt:bt_devices|P;Bluetooth Audio|audio_bt:bt_devices|P;"
  "Bluetooth Input|audio_bt:bt_devices|P;Device Trust|audio_bt:bt_trust|I;"
  "Transfer|none|M;Diagnostics|audio_bt:bt_status|P"),
 ("SEC", "Security and Permissions",
  "User Authentication|security:security_status|P;"
  "sudo Management|core:helper|P;Polkit|security:polkit_info|P;"
  "File Security|security:users_list|P;User Groups|security:groups_list|I;"
  "Firewall Security|security:firewall_status_ref|P;"
  "SSH Security|security:ssh_keys_list|P;Disk Encryption|security:luks_info|P;"
  "Secure Boot|security:secureboot_status|I;AppArmor|security:apparmor_status|I;"
  "Security Auditing|security:audit_recent|P;Malware Scanning|none|M;"
  "Package Verification|system_api:package_held|P;"
  "Secret Management|security:keyring_status|P;"
  "Privacy Controls|security:privacy_status|I;"
  "Session Security|security:session_security|P;"
  "Security Updates|security:security_updates|I;"
  "Access Control|core:permissions|I"),
 ("PWR", "Power and Battery Management",
  "Power Profiles|sys:power_mode|T;Battery Monitoring|sys:battery|I;"
  "Charging|hardware:battery_info|P;Suspend|core:suspend|P;"
  "Hibernate|none|M;Shutdown|core:shutdown|P;Restart|core:restart|P;"
  "Lid Management|none|M;Idle Management|small_controls:idle_timer|I;"
  "Screen Power|small_controls:lock_timer|P;CPU Power|sys:power_mode|P;"
  "Thermal Protection|hardware:thermal_info|P"),
 ("DSP", "Display and Graphics",
  "Monitor Discovery|system_api:mutter_display|I;"
  "Resolution|sys:display_info|P;Refresh Rate|sys:display_info|P;"
  "Scaling|sys:display_info|P;Multi-Monitor|system_api:mutter_display|P;"
  "Orientation|none|M;Brightness|sys:brightness|T;"
  "Night Light|sys:night_light|T;Color Profiles|system_api:colord_list|P;"
  "GPU Rendering|hardware:gpu_info|P;Graphics Drivers|hardware:driver_list|P;"
  "Screen Recording|sys:record_screen|P;Screen Sharing|none|M;"
  "Compositor|system_api:mutter_workspaces|P;"
  "Display Events|system_api:mutter_display|P"),
 ("PRN", "Printers, Scanners and Imaging",
  "Printer Discovery|system_api:cups_list|I;Printer Installation|none|M;"
  "Print Queue|system_api:cups_jobs|I;Printing|none|M;"
  "Printer Configuration|system_api:cups_default|P;"
  "CUPS|system_api:cups_list|P;Scanner Discovery|none|M;"
  "Scanning|none|M;Image Acquisition|none|M;"
  "Device Diagnostics|system_api:cups_list|P"),
 ("USR", "User, Accounts and Identity",
  "User Accounts|security:users_list|P;User Profiles|system_api:account_info|I;"
  "Password Management|security:password_change|P;"
  "Groups|security:groups_list|P;Permissions|security:groups_list|P;"
  "Login Management|os_core:session_list|P;Autologin|none|M;"
  "Home Directories|file:list|I;Environment|os_core:env_info|P;"
  "Locale|os_core:locale_info|P;Timezone|os_core:timezone_info|I;"
  "Accounts Integration|none|M"),
 ("ZOR", "GNOME and Zorin-Specific Services",
  "Zorin Appearance|sys:zorin_appearance|T;Zorin Software|none|M;"
  "Zorin Connect|none|M;Zorin Desktop Layouts|monitor_custom:layout_info|P;"
  "GNOME Shell|system_api:mutter_workspaces|P;GNOME Settings|sys:settings|T;"
  "GNOME Extensions|none|M;GNOME Keyring|security:keyring_status|P;"
  "GNOME Files|file:open|T;GNOME Terminal|desk:launch|I;"
  "GNOME Search|sys:search_apps|P;GNOME Notifications|small_controls:notifications_list|P;"
  "Desktop Portals|installer_ipc:portal_info|I;"
  "GSettings|monitor_custom:custom_status|I;GIO|file:list|P"),
 ("WEB", "Web Browser and Internet Applications",
  "Browser Discovery|browser:status|P;Browser Launch|desk:launch|T;"
  "Tab Management|browser:new_tab|T;Navigation|browser:open|I;"
  "DOM Automation|browser:snapshot|I;Accessibility Automation|browser:snapshot|I;"
  "Form Automation|browser:fill|I;Download Management|browser:download|P;"
  "Upload Management|browser:upload|P;Cookies|none|M;"
  "Browser Profiles|browser:status|P;Extensions|none|M;"
  "Bookmarks|none|M;Browser History|none|M;"
  "Browser Security|browser:status|P;Web Applications|none|M;"
  "Browser DevTools|none|M;Browser Sessions|browser:status|P;"
  "Media Controls|browser:yt_pause|I;Browser Verification|browser:snapshot|I"),
 ("DEV", "Development and Programming Environment",
  "IDE Management|dev:dev_versions|P;Code Editing|file:write|I;"
  "Project Management|dev:project_info|P;Terminal|core:shell|P;"
  "Python|dev:python_info|I;C / C++|dev:gcc_info|I;"
  "Rust|dev:rust_info|I;JavaScript|dev:node_info|I;"
  "Java|dev:java_info|I;Go|dev:go_info|I;"
  "Git|dev:git_status|I;GitHub|none|M;Debugging|none|M;"
  "Testing|dev:test_run|I;Build Systems|dev:build_run|I;"
  "Dependency Management|dev:project_info|P;IDE Extensions|none|M;"
  "LSP|none|M;Code Quality|none|M;Documentation|file:write|P;"
  "API Development|none|M;Database Development|data:db_clients|P;"
  "Debug Logs|os_core:log_tail|I;Deployment|none|M;"
  "Project Verification|dev:test_run|P"),
 ("VM", "Containers and Virtualization",
  "VirtualBox|none|M;QEMU|dev:virsh_list|P;KVM|dev:virsh_list|P;"
  "libvirt|dev:virsh_list|I;Docker|dev:docker_list|I;"
  "Podman|dev:podman_list|I;Docker Compose|dev:compose_list|P;"
  "Container Networks|dev:docker_list|P;Container Storage|dev:docker_list|P;"
  "Container Logs|none|M;Container Security|none|M;"
  "VM Networking|none|M;VM Storage|none|M;VM Snapshots|none|M;"
  "Resource Allocation|none|M"),
 ("DB", "Database and Data Management",
  "SQLite|data:sqlite_tables|I;PostgreSQL|data:db_clients|P;"
  "MySQL / MariaDB|data:db_clients|P;Redis|data:db_clients|P;"
  "MongoDB|data:db_clients|P;Database Connections|data:db_clients|P;"
  "Database Backup|data:db_backup|I;Database Restore|none|M;"
  "Database Monitoring|data:db_clients|P;Data Migration|data:csv_to_json|P;"
  "Database Security|data:sqlite_query|P;"
  "Data Import / Export|data:csv_to_json|I"),
 ("PRO", "Productivity and Office",
  "Document Management|productivity_media:doc_info|P;"
  "Spreadsheet Management|productivity_media:office_list|P;"
  "Presentation Management|productivity_media:office_list|P;"
  "PDF Management|productivity_media:pdf_info|I;"
  "Calendar|productivity_media:calendar_list|I;"
  "Notes|productivity_media:notes_list|I;"
  "Task Management|productivity_media:tasks_list|I;"
  "Email|none|M;Contacts|none|M;File Conversion|core:convert|P;"
  "Printing|system_api:cups_list|P;Search|file:find|I"),
 ("MED", "Multimedia and Creative Applications",
  "Video Player|desk:launch|T;Music Player|desk:media|I;"
  "Video Editing|none|M;Audio Editing|none|M;"
  "Image Editing|core:convert|P;Graphics Design|none|M;"
  "3D Applications|none|M;Screen Recording|sys:record_screen|P;"
  "Screenshot Utility|sys:screenshot|P;Media Conversion|core:convert|P;"
  "Media Metadata|productivity_media:media_metadata|I;"
  "Streaming|none|M;Webcam Applications|hardware:camera_list|P;"
  "Media Library|productivity_media:playlist_list|P"),
 ("ACC", "Accessibility and Semantic Understanding",
  "AT-SPI Registry|desk:atspi_health|I;Accessibility Tree|desk:snapshot|T;"
  "Accessible Names|desk:snapshot|T;Accessible Roles|desk:snapshot|I;"
  "Accessible States|desk:snapshot|P;Accessible Actions|input_hands:click_name|I;"
  "Text Interface|desk:snapshot|P;Component Interface|desk:snapshot|I;"
  "Selection Interface|small_controls:text_select_all|P;"
  "Focus Events|input_hands:active_window|P;"
  "Window Events|desk:windows|P;Object Events|desk:snapshot|P;"
  "Accessibility Coverage|desk:atspi_health|I;"
  "Semantic Element Search|input_hands:click_name|I;"
  "Semantic Interaction|input_hands:click_name|I;"
  "Accessibility Verification|desk:snapshot|I"),
 ("AG", "Desktop Automation and Agent Runtime",
  "Agent Runtime|core:harness_status|I;LLM Interface|core:voice|P;"
  "Tool Registry|core:harness_status|I;Tool Execution|core:harness_status|I;"
  "Task Planner|core:plan|P;Task Scheduler|core:reminder|P;"
  "Multi-Agent Coordination|none|M;Memory Manager|core:memory|P;"
  "State Manager|core:harness_status|I;Event Listener|small_controls:trigger_list|P;"
  "Action Verifier|core:auto_test|P;Error Recovery|core:harness_status|I;"
  "Context Manager|core:memory|P;Permission Manager|core:permissions|I;"
  "Execution History|core:diary|P;Undo Manager|core:undo|P;"
  "Background Agent|small_controls:trigger_list|P;"
  "Voice Interface|core:voice|P;Agent Health|core:harness_status|I;"
  "Self-Diagnostics|core:auto_test|P"),
 ("REM", "Remote Access and Device Integration",
  "SSH Client|remote_recovery:ssh_test|P;SSH Server|network:ssh_status|P;"
  "SFTP|remote_recovery:sftp_list|P;Remote Desktop|none|M;"
  "Zorin Connect|none|M;File Synchronization|none|M;"
  "Remote Monitoring|remote_recovery:remote_status|P;"
  "Remote Terminal|remote_recovery:ssh_test|P;"
  "Remote File Management|remote_recovery:sftp_list|P;"
  "Connection Security|remote_recovery:ssh_hosts|P"),
 ("REC", "System Maintenance and Recovery",
  "System Updates|remote_recovery:updates_check|I;"
  "Kernel Updates|remote_recovery:updates_check|P;"
  "Driver Updates|hardware:firmware_updates|P;"
  "Package Repair|remote_recovery:package_repair_check|P;"
  "Repository Repair|remote_recovery:package_repair_check|P;"
  "Disk Cleanup|remote_recovery:cleanup_scan|I;"
  "Log Cleanup|remote_recovery:cleanup_scan|P;"
  "Backup|remote_recovery:backup_home|I;"
  "Restore|remote_recovery:restore_backup|I;"
  "Recovery Mode|os_core:boot_info|P;Boot Repair|installer_ipc:bootloader_info|P;"
  "Filesystem Repair|none|M;Crash Analysis|remote_recovery:crash_logs|I;"
  "Service Recovery|remote_recovery:service_recovery|I;"
  "System Diagnostics|remote_recovery:diagnostics_full|I"),
 ("MON", "Monitoring, Observability and Diagnostics",
  "CPU Monitoring|monitor_custom:monitor_snapshot|I;"
  "Memory Monitoring|monitor_custom:monitor_snapshot|I;"
  "Disk Monitoring|monitor_custom:monitor_snapshot|I;"
  "Network Monitoring|network:bandwidth_info|P;"
  "Process Monitoring|os_core:process_list|I;"
  "Service Monitoring|os_core:health_status|I;"
  "Temperature Monitoring|hardware:thermal_info|I;"
  "Battery Monitoring|hardware:battery_info|I;"
  "Event Monitoring|os_core:log_tail|P;Log Analysis|os_core:log_tail|I;"
  "Performance Analysis|monitor_custom:monitor_snapshot|P;"
  "Alert Management|monitor_custom:alerts_list|P;"
  "Historical Metrics|monitor_custom:metrics_history|I;"
  "Agent Monitoring|core:harness_status|I;"
  "Failure Detection|os_core:health_status|P"),
 ("CUS", "Desktop Customization and Configuration",
  "Theme Manager|monitor_custom:theme_set|I;"
  "Icon Manager|monitor_custom:icon_theme_set|I;"
  "Cursor Manager|monitor_custom:cursor_theme_set|I;"
  "Font Manager|monitor_custom:font_set|I;"
  "Wallpaper Manager|sys:wallpaper_list|I;"
  "Layout Manager|monitor_custom:layout_info|P;"
  "Panel Configuration|monitor_custom:dock_info|P;"
  "Dock Configuration|monitor_custom:dock_info|P;"
  "Keyboard Shortcuts|monitor_custom:shortcut_list|I;"
  "Window Behavior|none|M;Workspace Configuration|system_api:mutter_workspaces|P;"
  "Notification Settings|sys:dnd|I;"
  "Accessibility Settings|sys:settings|I;"
  "Regional Settings|os_core:locale_info|P;"
  "Desktop Preferences|monitor_custom:custom_status|I"),
 ("INS", "Installation, Bootable Media and External System",
  "ISO Management|installer_ipc:iso_info|P;"
  "USB Preparation|installer_ipc:usb_list|I;"
  "Bootable USB|installer_ipc:bootable_create|P;"
  "Partition Management|installer_ipc:partition_list|P;"
  "Filesystem Formatting|none|M;"
  "ISO Verification|installer_ipc:iso_verify|I;"
  "Bootloader Inspection|installer_ipc:bootloader_info|I;"
  "Installation Media|installer_ipc:usb_list|P;"
  "External OS Detection|installer_ipc:external_os_list|I;"
  "Installation Diagnostics|installer_ipc:usb_list|P"),
 ("IPC", "System Integration and IPC",
  "D-Bus|installer_ipc:dbus_services|I;"
  "D-Bus Services|installer_ipc:dbus_services|I;"
  "D-Bus Signals|none|M;Desktop Portals|installer_ipc:portal_info|I;"
  "Unix Sockets|network:ports_list|P;Pipes|none|M;"
  "Shared Memory|none|M;Signals|os_core:process_list|P;"
  "System Calls|none|U;API Discovery|installer_ipc:dbus_introspect|I"),
]

_STATUS = {"T": "Tested", "I": "Implemented", "P": "Partial",
           "M": "Missing", "U": "Unsupported"}

CAPABILITIES = {}   # id -> dict
DEPARTMENTS = {}    # prefix -> dict(name, ids)
for _prefix, _name, _items in _RAW:
    _ids = []
    for _i, _item in enumerate(_items.split(";"), 1):
        _title, _route, _st = _item.split("|")
        _cid = f"{_prefix}-{_i:02d}"
        CAPABILITIES[_cid] = {"id": _cid, "dept": _prefix,
                              "dept_name": _name, "title": _title,
                              "route": _route,
                              "status": _STATUS[_st]}
        _ids.append(_cid)
    DEPARTMENTS[_prefix] = {"name": _name, "ids": _ids}

# Honest per-capability notes, shown by department_status() and in
# docs/DEPARTMENTS.md. Helper verbs that do not exist in
# scripts/grim-helper (only apt-update, apt-install, apt-remove,
# install-deb exist) cap a capability at Partial: the route can
# validate/report, but the privileged step is manual until the
# helper gains that verb.
_NOTES = {
    "SEC-02": "grim-helper verbs are only apt-update, apt-install, "
              "apt-remove, install-deb; no service, firewall, "
              "hostname or bootable-USB verb exists",
    "NET-08": "Partial: plain ufw read may work unprivileged, but "
              "grim-helper has no ufw-status/ufw-allow/ufw-deny "
              "verb, so rule changes are manual (sudo ufw ...)",
    "SEC-06": "Partial: reference read only; grim-helper has no "
              "ufw verb, firewall changes are manual (sudo ufw ...)",
    "INS-03": "Partial: target/ISO are validated and the exact "
              "manual dd command is given, but grim-helper has no "
              "bootable-create verb, so Grim cannot write the USB",
    "APP-03": "needs grim-helper installed once "
              "(./scripts/install-helper.sh); apt-install verb "
              "exists in the helper",
    "APP-04": "needs grim-helper installed once "
              "(./scripts/install-helper.sh); apt-remove verb "
              "exists in the helper",
    "PWR-04": "department route never suspends; say 'suspend' to "
              "use the dedicated normal-gate power path",
    "PWR-06": "department route never shuts down; say 'shut down' "
              "to use the dedicated always-confirm power path",
    "PWR-07": "department route never restarts; say 'restart' to "
              "use the dedicated always-confirm power path",
    "WEB-08": "downloads auto-save to ~/grim-downloads when a page "
              "starts one; this route only reports the last "
              "download, it does not start one",
}
# Core informational routes: capability lives in a dedicated voice
# tool; the department route only points at it (SKIP), so these are
# Partial here, never Tested/Implemented.
_CORE_INFO = {
    "voice": "the live voice session itself",
    "shell": "the shell_task voice tool",
    "convert": "the convert_file voice tool",
    "plan": "the plan_task voice tool",
    "reminder": "the reminder voice tool",
    "memory": "the recall_memory voice tool",
    "diary": "the diary_today/diary_search voice tools",
    "undo": "the undo_last voice tool",
    "auto_test": "the auto_test voice tool",
}
for _cap in CAPABILITIES.values():
    _kind, _, _act = _cap["route"].partition(":")
    if _cap["id"] in _NOTES:
        _cap["note"] = _NOTES[_cap["id"]]
    elif _kind == "core" and _act in _CORE_INFO:
        _cap["note"] = ("informational route only; use "
                        + _CORE_INFO[_act])
    elif _cap["route"] == "none":
        _cap["note"] = ("missing/manual: no Grim route; do it "
                        "manually or via another tool")
    else:
        _cap["note"] = ""

# Destructive / root / security-sensitive routes: always-confirm in
# the caller gate even in session/full mode, exact target echoed.
ALWAYS_CONFIRM_ROUTES = frozenset({
    "installer_ipc:bootable_create", "os_core:service_stop",
    "os_core:process_kill", "os_core:set_timezone",
    "os_core:set_hostname", "network:firewall_allow",
    "network:firewall_deny", "network:dns_set", "network:vpn_up",
    "network:proxy_set", "security:user_create",
    "security:user_delete", "security:password_change",
    "security:privacy_camera", "security:privacy_mic",
    "security:privacy_location", "audio_bt:bt_pair",
    "audio_bt:bt_untrust", "dev:git_commit", "dev:build_run",
    "dev:test_run", "data:sqlite_write",
    "productivity_media:pdf_merge", "remote_recovery:sftp_list",
    "remote_recovery:cleanup_run", "remote_recovery:backup_home",
    "remote_recovery:restore_backup",
    "remote_recovery:service_recovery", "core:shutdown",
    "system_api:fwupd_install", "system_api:package_remove",
    "system_api:udisks_unmount", "system_api:udisks_eject",
    "system_api:xinput_disable", "system_api:service_restart",
    "monitor_custom:shortcut_add",
    # Chief reclassification: persistent/connectivity/trust and
    # stored-automation mutations always confirm, even though the
    # hands modules do not list them in CONFIRM_ACTIONS.
    "os_core:service_enable", "os_core:service_disable",
    "network:wifi_connect", "network:wifi_disconnect",
    "network:vpn_down", "audio_bt:bt_trust",
    "system_api:cups_cancel", "system_api:fprintd_verify",
    "system_api:portal_screenshot",
    "small_controls:macro_record_start",
    "small_controls:macro_record_stop",
    "small_controls:macro_add_step",
    "small_controls:macro_delete",
    "small_controls:macro_replay",
    "small_controls:trigger_add",
    "small_controls:trigger_delete",
    "small_controls:file_watch_add",
    "small_controls:file_watch_delete",
    # Browser form fill / file upload: data leaves the page/machine.
    "browser:fill", "browser:upload",
    # Power: always-confirm in the caller gate; the department
    # route itself is an honest SKIP to the dedicated power path
    # (see _core_action), never a CONFIRM_REQUIRED loop.
    "core:restart", "core:suspend",
    # empty_trash is permanent/unrecoverable: always confirm.
    "file:empty_trash",
})

_MODULES = {}  # injectable for tests: name -> module-like


def _module(name):
    if name in _MODULES:
        return _MODULES[name]
    return importlib.import_module(f"hands.{name}")


def _route_parts(route):
    kind, _, act = route.partition(":")
    return kind, act


def _module_confirm(kind, act):
    try:
        mod = _module(kind)
    except Exception:
        return False
    fn = getattr(mod, "needs_confirm", None)
    if callable(fn):
        try:
            return bool(fn(act))
        except TypeError:
            try:
                return bool(fn(act, "", ""))
            except Exception:
                pass
        except Exception:
            pass
    return act in (getattr(mod, "CONFIRM_ACTIONS", ()) or ())


def _module_read_only(kind, act):
    try:
        mod = _module(kind)
    except Exception:
        return False
    return act in (getattr(mod, "READ_ONLY", ()) or ())


_READONLY_KINDS = {"desk": {"snapshot", "windows", "clipboard_get",
                            "atspi_health"},
                   # download = last-download status report only
                   "browser": {"snapshot", "status", "download"},
                   # informational core routes never mutate;
                   # shutdown/restart/suspend are always_confirm
                   "core": {"harness_status", "permissions", "diary",
                            "memory", "voice", "helper"}}

# Known actions for the non-hands-module route kinds. A differing
# override on these kinds is rejected outright (see classify), so
# this table only validates the default route itself against
# drift: an unknown default action fails closed as unavailable.
_KNOWN_KIND_ACTIONS = {
    "sys": {"wallpaper_list", "wallpaper_set", "theme", "accent",
            "zorin_appearance", "workspace", "brightness",
            "display_info", "night_light", "power_mode", "battery",
            "wifi", "bluetooth", "airplane", "settings",
            "search_apps", "dnd", "notifications", "screenshot",
            "record_screen", "record_audio", "play_media", "play",
            "open_media", "list_installed", "installed",
            "packages", "which_app", "which", "update_check",
            "system_info"},
    "file": {"list", "ls", "list_trash", "trash_list", "write",
             "write_file", "create_file", "copy", "copy_many",
             "copy_all_images", "copy_images", "move", "rename",
             "mkdir", "create_folder", "make_folder", "trash",
             "delete", "empty_trash", "info", "open", "find",
             "counts", "zip_make", "unzip", "zip_list", "zip_read"},
    "desk": {"snapshot", "windows", "launch", "close", "volume",
             "media", "clipboard_get", "atspi_health",
             "save_dialog", "open_menu"},
    "browser": {"open", "goto", "search", "click_ref",
                "click_text", "fill", "type", "press", "scroll",
                "back", "forward", "reload", "new_tab",
                "new_window", "switch_tab", "close_tab",
                "read_text", "upload", "yt_search", "yt_play",
                "yt_seek", "yt_volume", "yt_fullscreen",
                "yt_quality", "yt_pause", "yt_skip", "yt_subtitles",
                "close_browser",
                # wired in department_action below, not in
                # browser_hands.action()
                "snapshot", "status", "download"},
    "core": {"harness_status", "permissions", "shutdown",
             "restart", "suspend", "voice", "helper", "memory",
             "diary", "plan", "undo", "reminder", "auto_test",
             "convert", "shell"},
}
# Route kinds whose action override used to be silently ignored
# (the default ran instead). Differing overrides are now rejected.
_NO_OVERRIDE_KINDS = frozenset(
    {"none", "core", "desk", "browser", "sys", "file"})


def _normalize_action(action):
    return re.sub(r"[^a-z0-9]+", "_",
                  str(action or "").strip().lower()).strip("_")


def _known_actions(kind):
    """Known action names for a route kind, or None if the hands
    module cannot be loaded / declares no ACTIONS (fail closed)."""
    if kind in _KNOWN_KIND_ACTIONS:
        return _KNOWN_KIND_ACTIONS[kind]
    if kind == "none":
        return frozenset()
    try:
        actions = getattr(_module(kind), "ACTIONS", None)
    except Exception:
        return None
    if not actions:
        return None
    return frozenset(str(a).strip().lower() for a in actions)


def _reject_reason(cap, action):
    """Why this (capability, action) must not run, or None.
    Fail-closed: garbage, cross-kind and unknown actions, and
    differing overrides on sys/file/desk/browser/core/none."""
    kind, act = _route_parts(cap["route"])
    if action is None or str(action).strip() == "":
        # default route must itself be a known action
        known = _known_actions(kind)
        if kind != "none" and (known is None or act not in known):
            return (f"route {cap['route']} is not a known "
                    f"{kind} action")
        return None
    a = _normalize_action(action)
    if not a:
        return f"action {action!r} is not a valid action name"
    if a == act:
        return None  # explicit default is fine
    if kind in _NO_OVERRIDE_KINDS:
        return (f"action override {a!r} rejected for "
                f"{cap['id']} ({cap['route']}): {kind} routes take "
                "no override, only their default action; the "
                "override was NOT ignored-and-default-run")
    known = _known_actions(kind)
    if known is None:
        return (f"cannot verify action {a!r} for {kind} "
                "(module/ACTIONS unavailable); failing closed")
    if a not in known:
        return (f"unknown action {a!r} for {kind} "
                f"(capability {cap['id']}); failing closed")
    return None


def classify(dept_id, action=""):
    """-> (capability, effective_route, level) level in
    read_only|normal|always_confirm|unavailable.

    Fail-closed: unknown capability, Missing/Unsupported, a
    rejected/unknown action override, or an unknown default
    action all classify "unavailable" — never "normal"."""
    cap = CAPABILITIES.get(str(dept_id or "").strip().upper())
    if cap is None:
        return None, "", "unavailable"
    route = cap["route"]
    kind, act = _route_parts(route)
    if _reject_reason(cap, action) is not None:
        return cap, route, "unavailable"
    a = _normalize_action(action)
    if a and a != act:
        # only same-hands-module overrides reach here (validated)
        act, route = a, f"{kind}:{a}"
    if kind == "none" or cap["status"] in ("Missing", "Unsupported"):
        return cap, route, "unavailable"
    if route in ALWAYS_CONFIRM_ROUTES or act == "empty_trash" \
            or _module_confirm(kind, act):
        return cap, route, "always_confirm"
    if _module_read_only(kind, act) or \
            act in _READONLY_KINDS.get(kind, set()):
        return cap, route, "read_only"
    return cap, route, "normal"


def needs_confirm(dept_id, action=""):
    return classify(dept_id, action)[2] == "always_confirm"


def is_read_only(dept_id, action=""):
    return classify(dept_id, action)[2] == "read_only"


def coverage_counts():
    counts = {v: 0 for v in _STATUS.values()}
    for cap in CAPABILITIES.values():
        counts[cap["status"]] += 1
    counts["total"] = len(CAPABILITIES)
    counts["departments"] = len(DEPARTMENTS)
    return counts


def department_status(dept=""):
    """Machine-readable-ish status summary for voice/docs."""
    q = str(dept or "").strip().upper()
    counts = coverage_counts()
    if not q:
        lines = [f"Grim departments: {counts['departments']} "
                 "departments, "
                 f"{counts['total']} capabilities — "
                 + ", ".join(f"{k} {counts[k]}" for k in
                             ("Tested", "Implemented", "Partial",
                              "Missing", "Unsupported"))]
        for prefix, d in DEPARTMENTS.items():
            c = {}
            for cid in d["ids"]:
                s = CAPABILITIES[cid]["status"]
                c[s] = c.get(s, 0) + 1
            lines.append(f"{prefix} {d['name']}: " + ", ".join(
                f"{k} {v}" for k, v in sorted(c.items())))
        return "\n".join(lines)
    if q in CAPABILITIES:
        cap = CAPABILITIES[q]
        out = (f"{cap['id']} {cap['title']} [{cap['dept_name']}] "
               f"status={cap['status']} route={cap['route']}")
        if cap.get("note"):
            out += f" — {cap['note']}"
        return out
    if q in DEPARTMENTS:
        d = DEPARTMENTS[q]
        lines = [f"{q} {d['name']} ({len(d['ids'])} capabilities)"]
        for cid in d["ids"]:
            cap = CAPABILITIES[cid]
            line = (f"{cid} {cap['title']}: {cap['status']} "
                    f"({cap['route']})")
            if cap.get("note"):
                line += f" — {cap['note']}"
            lines.append(line)
        return "\n".join(lines)
    # fuzzy by name
    for prefix, d in DEPARTMENTS.items():
        if q.lower() in d["name"].lower():
            return department_status(prefix)
    return (f"ERROR: unknown department '{dept}'. Known: "
            + ", ".join(DEPARTMENTS))


def _desk_action(act, target, text):
    from hands import x11_hands as x
    if act == "snapshot":
        return x.snapshot()
    if act == "windows":
        wins = x.list_windows()
        if not wins:
            return x.list_windows_error() or "No windows open."
        return "\n".join(f"{w.get('id')} {w.get('title')}"
                         for w in wins[:30])
    if act == "launch":
        return x.launch_app(target or text)
    if act == "close":
        return x.close_window(target or text)
    if act == "volume":
        return x.volume(target or text or "get")
    if act == "media":
        return x.media(target or text or "play-pause")
    if act == "clipboard_get":
        return x.clipboard_get()
    if act == "atspi_health":
        return str(x.atspi_health())
    if act == "save_dialog":
        return x.save_file_dialog(target, text)
    if act == "open_menu":
        return x.open_menu()
    return f"ERROR: desk action '{act}' not wired in departments"


def _core_action(act, target, text):
    if act == "harness_status":
        from core import harness
        tools = harness.list_tools()
        return (f"Harness tools: {len(tools)}: "
                + ", ".join(t["name"] for t in tools))
    if act == "permissions":
        from core import permissions
        return f"Permission mode: {permissions.status()}"
    if act in ("shutdown", "restart", "suspend"):
        # Honest terminal SKIP, never CONFIRM_REQUIRED: the caller
        # gate already always-confirms these IDs, so returning a
        # confirm request here looped forever and never executed.
        # The department route does not power the machine off;
        # the dedicated voice power path does, after its own
        # always-confirm.
        say = {"shutdown": "shut down", "restart": "restart",
               "suspend": "suspend"}[act]
        asked = _normalize_action(f"{target} {text}")
        others = {"shutdown", "restart", "suspend"} - {act}
        if any(o in asked for o in others):
            return (f"ERROR: this route is {act} only, not "
                    f"{target or text!r}; use the matching PWR "
                    "capability or say the exact power action.")
        return (f"SKIP: department route does not {act} the "
                f"machine. Say '{say}' and Grim will ask for "
                "confirmation once, then do it via the dedicated "
                "power path. Nothing was powered off.")
    if act in _CORE_INFO:
        return (f"SKIP: department route is informational only "
                f"for this capability; use {_CORE_INFO[act]}. "
                "No action was run here.")
    if act == "helper":
        import os
        ok = os.path.exists("/usr/local/bin/grim-helper")
        verbs = ("verbs: apt-update, apt-install, apt-remove, "
                 "install-deb only (no service/firewall/hostname/"
                 "bootable verb)")
        return (f"grim-helper installed (sudo allowlist); {verbs}."
                if ok else
                "SKIP: grim-helper not installed. Fix: "
                f"./scripts/install-helper.sh once. {verbs}.")
    return f"ERROR: core action '{act}' not wired"


def department_action(dept_id, action="", target="", text=""):
    """Route one capability ID to its structured tool. Caller
    (agent.py) owns the permission gate via classify()."""
    cap, route, level = classify(dept_id, action)
    if cap is None:
        return (f"ERROR: unknown capability '{dept_id}'. "
                "Use department_status to list IDs.")
    if level == "unavailable":
        reason = _reject_reason(cap, action)
        if reason is not None:
            return (f"ERROR: {reason}. Nothing was run.")
        note = f" {cap['note']}." if cap.get("note") else ""
        return (f"SKIP: {cap['id']} {cap['title']} is "
                f"{cap['status']} — not implemented/unsupported yet."
                f"{note} Honest gap, no fake success.")
    kind, act = _route_parts(route)
    try:
        if kind == "desk":
            result = _desk_action(act, target, text)
        elif kind == "core":
            result = _core_action(act, target, text)
        elif kind == "sys":
            result = _module("system_hands").action(act, target, text)
        elif kind == "file":
            if act == "write":
                result = _module("files_hands").write_file(
                    target, text)
            else:
                result = _module("files_hands").action(
                    act, target, text)
        elif kind == "browser":
            mod = _module("browser_hands")
            if act == "snapshot":
                # browser_hands.action() has no snapshot verb;
                # snapshot() is the real aria-snapshot entry point.
                result = asyncio.run(mod.snapshot())
            elif act == "status":
                result = mod.browser_status() + " Use WEB-05 (browser snapshot) for page state."
            elif act == "download":
                # No download verb exists: pages start downloads,
                # _watch_downloads auto-saves them. Report only.
                last = getattr(mod, "_last_download", "") or ""
                dest = getattr(mod, "DOWNLOADS",
                               "~/grim-downloads")
                result = (f"Downloads auto-save to {dest} when a "
                          "page starts one; this route does not "
                          "start a download. Last download: "
                          + (last if last else
                             "none this session (WEB-05 snapshot "
                             "shows LAST_DOWNLOAD after one)"))
            else:
                result = asyncio.run(mod.action(act, target, text))
        else:
            mod = _module(kind)
            result = mod.action(act, target, text)
            if asyncio.iscoroutine(result):
                result = asyncio.run(result)
    except Exception as e:
        return f"ERROR: {cap['id']} {route} failed: {e}"
    return str(result)


def render_markdown():
    counts = coverage_counts()
    lines = [
        "# Grim — 29-Department Control Directory 💀🧠", "",
        "Master spec: text-only, structured tools, machine-readable",
        "state, verify results, no screenshot/vision reasoning.",
        "Native API > AT-SPI > input simulation. Destructive/root",
        "actions follow the normal gate with exact target (Once asks",
        "once, Session/Full/Autonomous direct; only shutdown/restart/pay",
        "always confirm). Passwords are",
        "never typed or stored.", "",
        f"**{counts['departments']} departments · "
        f"{counts['total']} capabilities** — "
        + " · ".join(f"{k} {counts[k]}" for k in
                     ("Tested", "Implemented", "Partial", "Missing",
                      "Unsupported")), "",
        "Status: Tested = verified live on Mirza's Zorin; "
        "Implemented = code + unit/mock tests, not live-proven; "
        "Partial = some ops / manual-only for safety, or a "
        "dedicated voice tool with an informational department "
        "route; Missing = not built (route `none`, missing/manual); "
        "Unsupported = API/hardware limit.",
        ""]
    for prefix, d in DEPARTMENTS.items():
        lines += [f"## {prefix} — {d['name']}", "",
                  "| ID | Capability | Status | Route | Note |",
                  "|---|---|---|---|---|"]
        for cid in d["ids"]:
            cap = CAPABILITIES[cid]
            note = (cap.get("note") or "—").replace("|", "/")
            lines.append(f"| {cid} | {cap['title']} | "
                         f"{cap['status']} | `{cap['route']}` | "
                         f"{note} |")
        lines.append("")
    lines += ["## Voice examples", "",
              "- “Grim, department status” / “NET department status”",
              "- “OS-01” (system info) · “NET-02 wifi scan” via "
              "department_action",
              "- “HW-02” CPU · “AUD-02” speakers · “SEC-10” AppArmor",
              "- Destructive IDs follow the normal gate with exact target (Once asks once, Session/Full/Autonomous direct).",
              ""]
    return "\n".join(lines)


if __name__ == "__main__":
    import sys
    if "--write-docs" in sys.argv:
        import os
        path = os.path.join(os.path.dirname(__file__), "..",
                            "docs", "DEPARTMENTS.md")
        with open(os.path.normpath(path), "w", encoding="utf-8") as f:
            f.write(render_markdown())
        print(f"wrote {os.path.normpath(path)}")
    else:
        print(department_status(sys.argv[1] if len(sys.argv) > 1
                                else ""))
