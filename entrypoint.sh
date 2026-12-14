#!/bin/sh
set -eu
umask 077

die() {
    echo "derper: $*" >&2
    exit 1
}

check_port() {
    case "$2" in
        ''|0*|*[!0-9]*|??????*) die "$1 must be an integer from 1 to 65535" ;;
    esac
    [ "$2" -le 65535 ] || die "$1 must be an integer from 1 to 65535"
}

# Accept the singular spelling used by the original Dockerfile.
verify=${DERP_ENABLE_VERIFY_CLIENTS-${DERP_ENABLE_VERIFY_CLIENT-true}}
[ "${DERP_ENABLE_VERIFY_CLIENT-$verify}" = "$verify" ] || die "Conflicting client verification settings"
case "$verify" in true|false) ;; *) die "DERP_ENABLE_VERIFY_CLIENTS must be true or false" ;; esac
case "$DERP_ENABLE_ACME" in true|false) ;; *) die "DERP_ENABLE_ACME must be true or false" ;; esac

socket=${DERP_TAILSCALED_SOCKET-/var/run/tailscale/tailscaled.sock}
backend_state() {
    tailscale --socket="$socket" status --json --peers=false | awk -F '"' '/"BackendState":/ {print $4}'
}

# A tailnet using only this DERP may stay in Starting until we serve it.
# Require an authorized netmap and a successful local identity lookup.
verification_ready() {
    case "$(backend_state)" in
        Starting|Running) tailscale --socket="$socket" whoami >/dev/null ;;
        *) return 1 ;;
    esac
}

if [ "${1-}" = healthcheck ]; then
    # Don't initiate ACME issuance from a periodic internal health probe.
    nc -z -w 2 127.0.0.1 "$DERP_HTTPS_PORT"
    if [ "$verify" = true ]; then
        verification_ready
    fi
    exit 0
fi

case "${DERP_DOMAIN-}" in
    ''|*[!A-Za-z0-9.-]*) die "Set DERP_DOMAIN to a valid hostname" ;;
esac
label='[A-Za-z0-9]([A-Za-z0-9-]{0,61}[A-Za-z0-9])?'
[ "${#DERP_DOMAIN}" -le 253 ] || die "DERP_DOMAIN too long"
echo "$DERP_DOMAIN" | grep -Eq "^$label(\\.$label)*$" ||
    die "Invalid DERP_DOMAIN"
check_port DERP_HTTPS_PORT "$DERP_HTTPS_PORT"
check_port DERP_STUN_PORT "$DERP_STUN_PORT"

# Do not allow extra arguments to override isolation, verification or listeners.
for arg do
    case "$arg" in
        -home=*|-accept-connection-limit=*|-accept-connection-burst=*|-tcp-keepalive-time=*) ;;
        *) die "Unsupported extra argument (use -flag=value for optional settings)" ;;
    esac
done
set -- derper -hostname "$DERP_DOMAIN" -stun-port "$DERP_STUN_PORT" \
    -certdir /certs -c /var/lib/derper/derper.key -a ":$DERP_HTTPS_PORT" "$@"

# Refuse to run two live servers with the same node identity.
exec 8>>/var/lib/derper/.lock
flock -n 8 || die "DERP state volume is already in use"
if [ "$DERP_ENABLE_ACME" = true ]; then
    case "$DERP_DOMAIN" in
        *.*[A-Za-z]*) ;;
        *) die "ACME requires a fully qualified domain name" ;;
    esac
    check_port DERP_HTTP_PORT "$DERP_HTTP_PORT"
    [ "$DERP_HTTPS_PORT" = 443 ] || die "ACME requires container HTTPS port 443"
    [ "$DERP_HTTP_PORT" != 443 ] || die "HTTP and HTTPS ports must differ"
    exec 7>>/certs/.lock
    flock -n 7 || die "ACME cache volume is already in use"
    set -- "$@" -certmode letsencrypt -http-port "$DERP_HTTP_PORT"
else
    for file in "/certs/$DERP_DOMAIN.crt" "/certs/$DERP_DOMAIN.key"; do
        [ -f "$file" ] && [ -r "$file" ] && [ -s "$file" ] || die "Missing, empty or unreadable $file"
    done
    set -- "$@" -certmode manual -http-port -1
fi

# Auto-detect the original socket bind mount (or its parent directory).
# Never start a daemon on top of a socket owned by another instance.
mode=${DERP_VERIFY_MODE-auto}
if [ -n "${DERP_TAILSCALED_SOCKET+x}" ] || grep -Eq ' (/var)?/run/tailscale(/tailscaled.sock)? ' /proc/self/mountinfo; then
    [ "$mode" != internal ] || die "Remove the external socket mount and path in internal mode"
    if [ "$mode" = auto ]; then mode=external; fi
fi
case "$mode" in auto|internal|external) ;; *) die "DERP_VERIFY_MODE must be auto, internal or external" ;; esac
if [ "$verify" = false ]; then
    [ "$mode" != external ] || die "External verification conflicts with DERP_ENABLE_VERIFY_CLIENTS=false"
    [ -z "${TS_AUTHKEY-}${TS_AUTHKEY_FILE-}" ] || die "TS auth key supplied but verification disabled"
    echo "WARNING: client verification is disabled" >&2
    exec "$@"
fi

if [ "$mode" = external ]; then
    [ -z "${TS_AUTHKEY-}${TS_AUTHKEY_FILE-}${TS_LOGIN_SERVER-}${TS_HOSTNAME-}" ] ||
        die "Configure login on the external tailscaled, not this container"
    case "$socket" in /*) ;; *) die "DERP_TAILSCALED_SOCKET must be an absolute path" ;; esac
    [ -S "$socket" ] || die "Missing tailscaled socket mount at $socket"
    verification_ready || die "External tailscaled is not logged in or unavailable"
    echo "Verifying via external tailscaled at $socket" >&2
    exec "$@" -verify-clients -socket "$socket"
fi

exec 9>>/var/lib/tailscale/.lock
flock -n 9 || die "Tailscale state volume is already in use"
ts_hostname=${TS_HOSTNAME:-${DERP_DOMAIN%%.*}}
case "$ts_hostname" in *[!A-Za-z0-9-]*) die "Invalid TS_HOSTNAME" ;; esac
echo "$ts_hostname" | grep -Eq "^$label$" || die "Invalid TS_HOSTNAME"
[ -z "${TS_AUTHKEY-}" ] || [ -z "${TS_AUTHKEY_FILE-}" ] || die "Set only one TS auth key source"
authkey=${TS_AUTHKEY-}
unset TS_AUTHKEY

# shellcheck disable=SC2329  # Called by the EXIT trap.
cleanup() {
    trap - EXIT INT TERM
    for pid in ${derp_pid-} ${login_pid-} ${ts_pid-}; do
        kill -TERM "$pid" 2>/dev/null || :
    done
    wait || :
}
trap 'cleanup' EXIT
trap 'exit 0' INT TERM

tailscaled --tun=userspace-networking --statedir=/var/lib/tailscale --socket="$socket" &
ts_pid=$!
# A socket file alone may be stale after an unclean shutdown.
for _ in $(seq 1 100); do
    state=$(backend_state 2>/dev/null)
    case "$state" in ''|NoState) ;; *) break ;; esac
    kill -0 "$ts_pid" 2>/dev/null || die "tailscaled exited during startup"
    sleep 0.1
done
case "$state" in ''|NoState) die "Timed out waiting for tailscaled" ;; esac

login() {
    server=${TS_LOGIN_SERVER:-https://controlplane.tailscale.com}
    set -- --accept-dns=false --accept-routes=false --hostname="$ts_hostname"
    # An existing profile reconnects automatically. Starting a second login
    # here can interrupt the first control connection on every restart.
    if verification_ready; then
        current=$(tailscale --socket="$socket" debug prefs | awk -F '"' '/"ControlURL":/ {print $4}')
        [ "$current" = "$server" ] || die "TS_LOGIN_SERVER differs from saved session; use a new state volume"
        unset authkey
        tailscale --socket="$socket" set "$@"
        return
    fi
    set -- tailscale --socket="$socket" up --login-server="$server" "$@"
    # Reuse an existing session without consuming another one-time key.
    if [ "$state" = NeedsLogin ]; then
        if [ -n "${TS_AUTHKEY_FILE-}" ]; then
            if [ ! -f "$TS_AUTHKEY_FILE" ] || [ ! -r "$TS_AUTHKEY_FILE" ] ||
                ! grep -q '[^[:space:]]' < "$TS_AUTHKEY_FILE"; then
                die "Unreadable or empty TS_AUTHKEY_FILE"
            fi
            set -- "$@" --auth-key="file:$TS_AUTHKEY_FILE"
        elif [ -n "$authkey" ]; then
            case "$authkey" in *[![:space:]]*) ;; *) die "TS_AUTHKEY contains only whitespace" ;; esac
            set -- "$@" --auth-key=file:/dev/stdin
        else
            echo "Tailscale login required. Open the link below to sign in. DERP will wait for authorization." >&2
        fi
    fi
    # Keep secrets out of argv and logs. A keyless first login prints a URL.
    printf '%s' "$authkey" | "$@" &
    login_pid=$!
    unset authkey
    while kill -0 "$login_pid" 2>/dev/null; do
        verification_ready && return 0
        kill -0 "$ts_pid" 2>/dev/null || die "tailscaled exited during login"
        sleep 1
    done
    wait "$login_pid" || die "Tailscale login failed"
    unset login_pid
    verification_ready || die "Tailscale identity unavailable"
}

login
"$@" -verify-clients -socket "$socket" &
derp_pid=$!
# BusyBox wait -n can miss failed jobs. Check both PIDs, including while
# tailscale up is still waiting for a DERP connection.
while kill -0 "$ts_pid" 2>/dev/null && kill -0 "$derp_pid" 2>/dev/null; do
    if [ -n "${login_pid-}" ] && ! kill -0 "$login_pid" 2>/dev/null; then
        wait "$login_pid" || die "Tailscale login failed"
        unset login_pid
    fi
    sleep 1
done
die "derper or tailscaled exited"
