#!/bin/sh
# Runs the integration tests in test/cases/ (see test/README.md) against juno
# servers listening on free local ports in a temporary directory: a.test and
# b.test, linked with JELP, and c.test, d.test and e.test for built-in accounts.
# Some tests also link fake servers to the first: fake.test (JELP), fake6.test
# (TS6) and services6.test (TS6, linked as atheme so it counts as services).
#
# Needs perl with juno's dependencies (see README; local/ is used if present)
# and python3.
#
# usage: test/run.sh [file or test name ...]
#   test/run.sh                 every test
#   test/run.sh cap monitor     the tests in cases/cap.py and cases/monitor.py
#   test/run.sh cap_req_case_sensitive    one test
set -eu

ROOT=$(cd "$(dirname "$0")/.." && pwd)
WORK=$(mktemp -d "${TMPDIR:-/tmp}/juno-test.XXXXXX")
PIDS=

if [ -d "$ROOT/local/lib/perl5" ]; then
    export PERL5LIB="$ROOT/local/lib/perl5${PERL5LIB:+:$PERL5LIB}"
fi

finish() {
    status=$?
    for pid in $PIDS; do kill "$pid" 2>/dev/null || true; done
    wait 2>/dev/null || true
    if [ $status -eq 0 ]; then
        rm -rf "$WORK"
    else
        echo "test servers' files are in $WORK" >&2
    fi
}
trap finish EXIT
trap 'exit 1' INT TERM

# ports NAME...: free local ports, in the variables with these names. none of
# them is one that an earlier call found.
PORTS=
ports() {
    _free=$(python3 -c '
import socket, sys
want, taken, free, held = int(sys.argv[1]), set(sys.argv[2:]), [], []
while len(free) < want:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    held.append(s)                  # kept open, so it is not found again
    port = str(s.getsockname()[1])
    if port not in taken:
        free.append(port)
print(*free)
' "$#" $PORTS)
    PORTS="$PORTS $_free"
    for _name in "$@"; do
        eval "$_name=\${_free%% *}"
        _free=${_free#* }
    done
}

# a client and a server port for each server, a TS6 port and a
# TLS client port; then c.test's client, server, TS6 and TLS ports, and the
# fake LDAP server and token endpoint that its accounts are checked against;
# then d.test's client, server and TLS ports and its fake registration hook;
# then e.test's client and server ports
ports A_CLIENT A_SERVER B_CLIENT B_SERVER A_TS6 A_SSL \
    C_CLIENT C_SERVER C_TS6 C_SSL LDAP_PORT OAUTH_PORT \
    D_CLIENT D_SERVER D_SSL HOOK_PORT E_CLIENT E_SERVER

# the TLS port needs IO::Async::SSL and certificates: one for the server, and
# a client certificate for SASL EXTERNAL. without them, those tests are skipped.
A_LISTEN="ts6port = [ $A_TS6 ]"
C_LISTEN="ts6port = [ $C_TS6 ]"
D_LISTEN=
if perl -MIO::Async::SSL -e1 2>/dev/null && command -v openssl >/dev/null; then
    mkdir -p "$WORK/ssl"
    for c in server client; do
        openssl req -x509 -newkey rsa:2048 -nodes -days 2 -subj "/CN=$c" \
            -keyout "$WORK/ssl/$c.key" -out "$WORK/ssl/$c.pem" 2>/dev/null
    done
    A_LISTEN="$A_LISTEN
    sslport = [ $A_SSL ]"
    C_LISTEN="$C_LISTEN
    sslport = [ $C_SSL ]"
    D_LISTEN="sslport = [ $D_SSL ]"
    export JUNO_TEST_A_SSL="$A_SSL" JUNO_TEST_SSL_DIR="$WORK/ssl"
    export JUNO_TEST_C_SSL="$C_SSL" JUNO_TEST_D_SSL="$D_SSL"
fi

# What one feature's tests need from the servers is in a file of its own,
# test/conf/<feature>.sh, so that two features never change the same lines of
# this one. Those files are run here, in order of name. They say what they
# need with ports (above) and with:
#
#   modules SERVER NAME...   load modules
#   listen SERVER OPTION     an option for the server's [ listen ] block
#   link SERVER OPTION       an option for its [ connect ] block to the server
#                            it's linked to
#   conf SERVER TEXT         more configuration, at the end of its file
#   have_tls                 true if the servers have TLS ports
#
# SERVER is a, b, c, d or e, or all. What the tests then need to know, like a
# port, is exported as JUNO_TEST_SOMETHING.
NL='
'
give() {    # give KIND SERVER TEXT
    _servers=$2
    [ "$_servers" != all ] || _servers='a b c d e'
    for _s in $_servers; do
        case $_s in
            a|b|c|d|e) ;;
            *) echo "test/conf: there is no $_s.test" >&2; exit 1 ;;
        esac
        eval "_had=\${GIVEN_$1_$_s:-}"
        eval "GIVEN_$1_$_s=\${_had:+\$_had\$NL}\$3"
    done
}
modules() {
    _to=$1
    shift
    for _m in "$@"; do give modules "$_to" "    $_m"; done
}
listen()   { give listen "$1" "    $2"; }
link()     { give link "$1" "    $2"; }
conf()     { give conf "$1" "$2"; }
have_tls() { [ -d "$WORK/ssl" ]; }

for _f in "$ROOT"/test/conf/*.sh; do
    [ -e "$_f" ] || continue
    . "$_f"
done

# setup NAME SID CLIENT_PORT SERVER_PORT PEER PEER_PORT EXTRA_CONNECT_OPTION
#       EXTRA_LISTEN_OPTION [EXTRA_MODULE [EXTRA_CONFIG]]
setup() {
    dir="$WORK/$1"
    mkdir -p "$dir/etc" "$dir/var/log" "$dir/db"
    for f in bin lib modules VERSION; do
        ln -s "$ROOT/$f" "$dir/$f"
    done
    ln -s "$ROOT/etc/default.conf" "$dir/etc/default.conf"
    ln -s "$ROOT/etc/ircd.motd.example" "$dir/etc/ircd.motd.example"
    if [ -d "$WORK/ssl" ]; then
        mkdir -p "$dir/etc/ssl"
        cp "$WORK/ssl/server.pem" "$dir/etc/ssl/cert.pem"
        cp "$WORK/ssl/server.key" "$dir/etc/ssl/key.pem"
    fi

    # every test client connects from the same address
    sed -e 's/^\( *max_perip *= *\)[0-9]*/\1500/' \
        -e 's/^\( *max_globalperip *= *\)[0-9]*/\11000/' \
        "$ROOT/etc/class.conf" > "$dir/etc/class.conf"

    # what the files in test/conf/ gave this server
    eval "more_modules=\${GIVEN_modules_$1:-} more_listen=\${GIVEN_listen_$1:-}"
    eval "more_link=\${GIVEN_link_$1:-} more_conf=\${GIVEN_conf_$1:-}"

    cat > "$dir/etc/ircd.conf" <<CONF
[ server ]
    network     = 'TestNet'
    name        = '$1.test'
    description = 'test server $1.test'
    id          = $2
[ api ]
    Core
    Alias
    SASL
    JELP
    TS6
    Channel::Invite
    Channel::Key
    Channel::Limit
    Channel::Secret
    Channel::OpModerate
    Channel::Fantasy
    Channel::NoColor
    Ban::Kline
    Ban::Resv
    Monitor
    Setname
    Utf8Only
    Modules
    Cloak
    Grant
    ${9:-}
$more_modules
[ file ]
    motd = 'etc/ircd.motd.example'
    log  = 'var/log/ircd.log'
[ users ]
    automodes = '+ix'
    client_tag_deny = [ 'example/blocked', '+example/blocked', '-ok', 'example/blocked2', 'example/blocked' ]
[ limit ]
    batch_lines = 5
    batch_secs  = 2
[ services ]
    nickserv = 'NickServ'
    saslserv = 'SaslServ'
    saslserv_plain_tls_only = off       # most tests speak plaintext,
    saslserv_ip_failures    = 1000      # and all of them from 127.0.0.1
[ listen: 127.0.0.1 ]
    port = [ $3, $4 ]
    $8
$more_listen
[ connect: $5.test ]
    address          = [ '127.0.0.1' ]
    port             = $6
    send_password    = 'test'
    receive_password = 'test'
    encryption       = 'none'
    $7
$more_link
[ connect: fake.test ]
    address          = [ '127.0.0.1' ]
    send_password    = 'test'
    receive_password = 'test'
    encryption       = 'none'
[ connect: fake6.test ]
    address          = [ '127.0.0.1' ]
    send_password    = 'test'
    receive_password = 'test'
    encryption       = 'none'
    ircd             = 'charybdis'
[ connect: services6.test ]
    address          = [ '127.0.0.1' ]
    send_password    = 'test'
    receive_password = 'test'
    encryption       = 'none'
    ircd             = 'atheme'
[ oper: admin ]
    class      = 'netadmin'
    host       = [ '*@*' ]
    password   = 'test'
    encryption = 'none'
    flags      = [ 'all' ]
    notices    = [ 'all' ]
[ oper: salted ]
    class      = 'netadmin'
    host       = [ '*@*' ]
    password   = '\$pbkdf2-sha256\$i=1000\$6OC6hSfCGPZPM4v5SfQ9tw\$f1Y3u/oMuXIYsgj76n7vDIF4lE/0hFXQ7t9w+8PlYA0'
    encryption = 'pbkdf2'
    flags      = [ 'all' ]
[ include: class.conf ]
${10:-}
$more_conf
CONF

    (cd "$dir" && exec perl bin/ircd "$dir" NOFORK > "$dir/out.log" 2>&1) &
    PIDS="$PIDS $!"
}

# a.test keeps its configuration file in sync with CONFSET; b.test doesn't.
setup a 0 "$A_CLIENT" "$A_SERVER" b "$B_SERVER" '' "$A_LISTEN" Configuration::Set \
"[ confset ]
    write_file = on"
sleep 2
setup b 1 "$B_CLIENT" "$B_SERVER" a "$A_SERVER" 'autoconnect
    auto_timer       = 3' '' Configuration::Set

# c.test isn't linked to a.test or b.test. it is its own SASL agent (Account),
# checking accounts against fake identity provider endpoints run by the tests.
# it also keeps permanent channels, which a test restarts it to check.
# e.test, below, links to it and runs Account too; their accounts are synced.
# the link is plaintext, so it needs unsafe_plaintext_accounts.
ACCOUNTS_CONF="[ accounts ]
    ldap_url             = 'ldap://127.0.0.1:$LDAP_PORT'
    ldap_bind_dn         = 'uid=%s,ou=people,dc=example,dc=test'
    oauth_introspect_url = 'http://127.0.0.1:$OAUTH_PORT/oauth2/token/introspect'
    oauth_client_id      = 'juno'
    oauth_client_secret  = 'juno-secret'
    oauth_allowed_clients = [ 'juno', 'webapp' ]
    ldap_search_dn       = 'uid=lookup,ou=people,dc=example,dc=test'
    ldap_search_password = 'lookup-password'
    register             = on
    register_email_req   = off
    register_tls_only    = off
    register_per_ip      = 1000
    register_reserved    = [ 'reserved', 'staff-*' ]"
setup c 2 "$C_CLIENT" "$C_SERVER" e "$E_SERVER" \
    'unsafe_plaintext_accounts = on' "$C_LISTEN" 'Account
    Channel::Permanent' \
"$ACCOUNTS_CONF
[ oper: byaccount ]
    class   = 'netadmin'
    host    = [ '*@*' ]
    account = [ 'CAROL' ]
    flags   = [ 'all' ]
[ oper: elsewhere ]
    class   = 'netadmin'
    host    = [ '*@host.example' ]
    account = [ 'dave' ]
    flags   = [ 'all' ]"

# d.test isn't linked either. its Account has no identity provider at all,
# only local passwords, and registrations go through a fake hook. its TLS port
# accepts only TLS 1.3, while a.test's has the default minimum (1.2).
setup d 3 "$D_CLIENT" "$D_SERVER" nowhere 1 '' "$D_LISTEN" Account \
"[ accounts ]
    register         = on
    register_email_req = off
    register_url    = 'http://127.0.0.1:$HOOK_PORT/register'
    register_secret  = 'hook-secret'
    register_timeout = 2
    register_per_ip  = 2
[ ssl ]
    min_version = 'TLSv1.3'"

# e.test is linked to c.test and also runs Account, with the same identity
# provider. accounts registered on either are synced to the other, and each
# serves its own clients. like c.test, it opers carol by account.
setup e 4 "$E_CLIENT" "$E_SERVER" c "$C_SERVER" 'autoconnect
    auto_timer       = 3
    unsafe_plaintext_accounts = on' '' Account \
"$ACCOUNTS_CONF
[ oper: byaccount ]
    class   = 'netadmin'
    host    = [ '*@*' ]
    account = [ 'carol' ]
    flags   = [ 'all' ]"

export JUNO_TEST_D="$D_CLIENT" JUNO_TEST_HOOK="$HOOK_PORT" JUNO_TEST_E="$E_CLIENT"
export JUNO_TEST_A="$A_CLIENT" JUNO_TEST_B="$B_CLIENT" JUNO_TEST_A_TS6="$A_TS6"
export JUNO_TEST_C="$C_CLIENT" JUNO_TEST_C_SERVER="$C_SERVER" JUNO_TEST_C_TS6="$C_TS6"
export JUNO_TEST_LDAP="$LDAP_PORT" JUNO_TEST_OAUTH="$OAUTH_PORT"
export JUNO_TEST_C_LOG="$WORK/c/var/log/ircd.log"
export JUNO_TEST_LOG="$WORK/a/var/log/ircd.log"
python3 "$ROOT/test/run.py" --wait-link
python3 "$ROOT/test/run.py" "$@"
