#!/bin/bash
set -eu

inject_theme() {
    local file="$1" app="$2"
    local base="https://themepark.tail00c2ce.ts.net"
    if [[ ! -f "$file" ]]; then
        echo "Theme Park: missing $file" >&2
        return 1
    fi
    if grep -Fq 'data-themepark-managed' "$file"; then
        return 0
    fi
    if ! grep -Fq '</head>' "$file"; then
        echo "Theme Park: missing closing head in $file" >&2
        return 1
    fi

    # Arr rewrites double-quoted asset URLs as local UI paths.
    local links="<link data-themepark-managed rel='stylesheet' href='$base/css/base/$app/$app-base.css'><link rel='stylesheet' href='$base/css/theme-options/current.css'>"
    sed -i "s|</head>|\\n$links\\n</head>|" "$file"
    echo "Theme Park: applied to $file"
}

if [[ "${BASH_SOURCE[0]}" == "$0" ]]; then
    app="${HOSTNAME#servarr-}"
    app="${app%%-*}"
    case "$app" in
        lidarr|prowlarr|radarr|sonarr)
            inject_theme "/app/$app/bin/UI/index.html" "$app"
            inject_theme "/app/$app/bin/UI/login.html" "$app"
            ;;
        *)
            echo "Theme Park: unsupported pod name: $HOSTNAME" >&2
            exit 1
            ;;
    esac
fi
