# Configuration

This file documents ALL configuration options. Because juno is so excessively
configurable, the less frequently used ones are omitted from the
[example configuration](https://github.com/cooper/juno/blob/master/etc/ircd.conf.example)
but are present here.

* [Server info](#server-info)
* [Modes](#modes)
  * [User modes](#user-modes)
  * [Channel modes](#channel-modes)
  * [Channel status modes](#channel-status-modes)
* [Modules](#modules)
* [Maximum values](#maximum-values)
* [Classes](#classes)
  * [Default class](#default-class)
  * [User classes](#user-classes)
  * [Server classes](#server-classes)
  * [IRC operator classes](#irc-operator-classes)
* [File paths](#file-paths)
* [SSL](#ssl)
* [Administrative info](#administrative-info)
* [Server options](#server-options)
* [User options](#user-options)
* [Channel options](#channel-options)
  * [Fantasy commands](#fantasy-commands)
* [Services options](#services-options)
* [Accounts](#accounts)
* [Listening](#listening)
  * [WebSocket](#websocket)
  * [Proxies](#proxies)
* [Server uplinks](#server-uplinks)
* [IRC operators](#irc-operators)
* [Command aliases](#command-aliases)
* [DNS blacklists](#dns-blacklists)
* [IRCd definitions](#ircd-definitions)

## Server info

Basic server info.

    [ server ]

        network     = 'JunoDevNet'                  # network name
        name        = 'devserver.example.com'       # server name
        description = 'juno development server'     # server description
        sex         = 'male'                        # server gender
        id          = 0                             # server ID (must be unique and integral)
        casemapping = 'rfc1459'                     # 'rfc1459' or 'ascii'
                                                    # you MUST use rfc1459 if using TS6
        icon        = 'https://example.org/icon.png'  # network icon URL (optional)

`icon` is advertised in RPL_ISUPPORT as `draft/ICON` (the draft IRCv3
[network icon](https://ircv3.net/specs/extensions/network-icon) token) so
clients can show it next to the network name. It's left out of RPL_ISUPPORT
when not set. It must be an `http` or `https` URL with no spaces; use `https`,
since clients may refuse to fetch an icon over plain `http`. An `icon` that
isn't one is not advertised, and the server logs a warning. The URL is passed
through as written, so it may contain the `{size}` template, which clients
replace with the size they want in pixels (e.g.
`https://example.org/icon.png?size={size}`); the server hosting the image
should also answer the literal `{size}` with a default size. The image should
be square. juno doesn't serve it; host it wherever clients can reach it.

## Modes

Mode definitions. These are omitted from the example configuration because,
when not otherwise specified, defaults are used. These are merely mappings;
you can safely define modes which may not even be present on the server
(due to the providing modules not being loaded) without breaking things.

### User modes

    [ modes: user ]

        ircop         = 'o'                         # IRC operator                         (o)
        invisible     = 'i'                         # invisible mode                       (i)
        ssl           = 'z'                         # SSL connection                       (z)
        registered    = 'r'                         # registered nickname                  (r)
        service       = 'S'                         # network service                      (S)
        deaf          = 'D'                         # does not receive channel messages    (D)
        admin         = 'a'                         # server administrator                 (a)
        wallops       = 'w'                         # receives wallops                     (w)
        bot           = 'B'                         # marks user as a bot                  (B)
        cloak         = 'x'                         # hostname cloaking                    (x)

### Channel modes

- `mode_normal` - no parameter
- `mode_param` - parameter always
- `mode_pset` - parameter only when setting
- `mode_list` - banlike/list mode
- `mode_key` - channel key (special case)

```
[ modes: channel ]

    no_ext        = [ mode_normal, 'n' ]        # no external channel messages         (n)
    protect_topic = [ mode_normal, 't' ]        # only operators can set the topic     (t)
    invite_only   = [ mode_normal, 'i' ]        # you must be invited to join          (i)
    free_invite   = [ mode_normal, 'g' ]        # you do not need op to invite         (g)
    free_forward  = [ mode_normal, 'F' ]        # you do not need op in forwad channel (F)
    oper_only     = [ mode_normal, 'O' ]        # you need to be an ircop to join      (O)
    moderated     = [ mode_normal, 'm' ]        # only voiced and up may speak         (m)
    secret        = [ mode_normal, 's' ]        # secret channel                       (s)
    private       = [ mode_normal, 'p' ]        # private channel, hide and no knocks  (p)
    ban           = [ mode_list,   'b' ]        # channel ban                          (b)
    mute          = [ mode_list,   'Z' ]        # channel mute ban                     (Z)
    except        = [ mode_list,   'e' ]        # ban exception                        (e)
    invite_except = [ mode_list,   'I' ]        # invite-only exception                (I)
    access        = [ mode_list,   'A' ]        # Channel::Access module list mode     (A)
    limit         = [ mode_pset,   'l' ]        # Channel user limit mode              (l)
    forward       = [ mode_pset,   'f' ]        # Channel forward mode                 (f)
    key           = [ mode_key,    'k' ]        # Channel key mode                     (k)
    permanent     = [ mode_normal, 'P' ]        # do not destroy channel when empty    (P)
    reg_only      = [ mode_normal, 'r' ]        # only registered users can join       (r)
    ssl_only      = [ mode_normal, 'S' ]        # only SSL users can join              (S)
    strip_colors  = [ mode_normal, 'c' ]        # strip mIRC color codes from messages (c)
    op_moderated  = [ mode_normal, 'z' ]        # send blocked messages to channel ops (z)
    join_throttle = [ mode_pset,   'j' ]        # limit join frequency N:T             (j)
    no_forward    = [ mode_normal, 'Q' ]        # do not forward users to this channel (Q)
    large_banlist = [ mode_normal, 'L' ]        # allow lots of entries on lists       (L)
```

### Channel status modes

Format is `[ letter, preix, weight, weight to set ]`. Higher weight has more
privileges. Weight `0` is the reference point which should always refer to a
normal channel op.

If the last element is omitted, then any user with weight greater than or equal
to a given status mode can give/take that mode.

The default behavior is that admins can give/take admin,
but halfops cannot give/take halfop. Only ops or higher can.

Note that anything less than -1 (halfop) cannot set/unset any status. This is
because they cannot set any channel modes.

    [ prefixes ]

        owner  = [ 'q', '~',  2    ]                # channel owner                        (q)
        admin  = [ 'a', '&',  1    ]                # channel administrator                (a)
        op     = [ 'o', '@',  0    ]                # channel operator                     (o)
        halfop = [ 'h', '%', -1, 0 ]                # channel half-operator                (h)
        voice  = [ 'v', '+', -2    ]                # voiced channel member                (v)

## Modules

Each entry to the `[api]` block is a module name to load on start. This section
is here merely for demonstration; for a more up-to-date list of available
modules, see [this document](modules.md).

    [ api ]

        # Basic stuff

        Core                        # Loads core commands, modes, etc.
        Resolve                     # Resolve hostnames
        Ident                       # Resolve user identities (ident protocol)
        Cloak                       # Hostname cloaking
        Alias                       # Support for command aliases
        SASL                        # Support for SASL authentication (for services)
        #Account                    # Built-in account services (SASL agent)
        JELP                        # Juno Extensible Linking Protocol
        #TS6                        # TS6 linking protocol

        # Channel features

        Channel::Fantasy            # Fantasy commands
        Channel::Access             # Access list mode (+A)
        Channel::Invite             # Invitation support (INVITE, +i, +I, +g)
        Channel::Key                # Key support (+k)
        Channel::Limit              # Member limit support (+l)
        Channel::Secret             # Secret/private channel support (+s/+p)
        Channel::OperOnly           # Oper-only channel support (+O)
        Channel::Forward            # Channel forward support (+f, +F)
        Channel::Mute               # Mute/quiet bans (+Z)
        Channel::TopicAdditions     # Commands to prepend or append topic
        Channel::Permanent          # Preserve empty channels, make permanent (+P)
        Channel::RegisteredOnly     # Registered only channel support (+r)
        Channel::SSLOnly            # SSL users only channel support (+S)
        Channel::NoColor            # Strip colors from messages (+c)
        Channel::OpModerate         # Sends blocked messages to chanops (+z)
        Channel::ModeSync           # Improves channel mode synchronization
        Channel::JoinThrottle       # Prevents channel join flooding (+j)
        Channel::LargeList          # Enable large ban lists (+L)
        
        # Server management

        Modules                     # Manage IRCd modules directly from IRC
        Git                         # Manage IRCd git repository directly from IRC
        #Configuration::Set         # Manage IRCd configuration directly from IRC
        Reload                      # Reload or upgrade the IRCd in 1 command
        Grant                       # grant user oper flags from IRC
        #Health                     # Health and metrics endpoint for monitoring
        #Eval                       # Evaluate Perl code directly from IRC

        # Global ban support

        Ban::Dline                  # server/user IP ban (D-Line/Z-Line)
        Ban::Kline                  # user hostmask ban (K-Line)
        Ban::Resv                   # nick and channel reservations (required for services)

        # Extras

        Monitor                     # IRCv3 client availability notifications
        #Setname                    # IRCv3 real name changes (SETNAME)
        #Redact                     # IRCv3 message redaction (REDACT, draft)
        #Utf8Only                   # IRCv3 UTF8ONLY: reject messages that aren't UTF-8
        #WebSocket                  # IRCv3 WebSocket for web clients (wsport, wssslport)
        DNSBL                       # Built-in host blacklist checking
        #LOLCAT                     # SPEEK LIEK A LOLCATZ!


## Maximum values

Limits and maximum lengths.

    [ limit ]

        connection  = 100                           # max local connections

        # batches clients send (see IRCv3 client-batch)

        batch_lines = 100                           # lines in a batch
        batch_bytes = 65536                         # bytes in a batch
        batch_secs  = 10                            # seconds a batch can stay open
        
        # Maximum number of characters in:
        
        nick        = 32                            # nicknames
        topic       = 1000                          # channel topics
        kickmsg     = 300                           # kick messages
        channelname = 50                            # channel names
        away        = 100                           # away messages
        key         = 50                            # channel keys
        realname    = 100                           # real names

The `realname` limit applies to the `USER` command and [`SETNAME`](modules.md#setname).
Longer real names are truncated by `USER` and rejected by `SETNAME`.

Like the other limits on connections, the batch limits can be set for a
connection class as `max_batch_lines`, `max_batch_bytes` and `max_batch_secs`.
Lines of a batch also count toward the lines per second limit (`lines_sec`)
as they arrive, not just when the batch is closed.

## Classes

Connection classes are used for both users and servers.

Default classes are included in `etc/class.conf`.


### Default class

Example default class.

This is used as a base for all connections.

    [ class: default ]

        # Base class for all connections

        max_perip       = 3                         # local  connections per IP address
        max_globalperip = 5                         # global connections per IP address
        max_client      = 80                        # users

### User classes

Example user class.

It should have `allows_users` which matches `ident@host` masks. This is used for
all users.

    [ class: users ]

        # Base class for all users

        extends         = 'default'                 # inherit from default
        allow_users     = '*@*'                     # allow all users to fit this class
        
        max_bytes_line  = 2048                      # bytes per line
        max_lines_sec   = 30                        # lines per second
        max_channel     = 100                       # channels a user can be in at once
        max_monitor     = 100                       # monitor entries; off = unlimited
        
        ping_freq       = 30                        # how often to send pings
        ping_timeout    = 120                       # seconds with no pong to drop user

Example restricted user class.

This example allows users matching the given mask to have higher queue limits.

    [ class: lanusers ]

        # Example user class with increased limits, requiring a specified mask
        # and password

        extends         = 'users'                   # inherit from users
        allow_users     = '*@192.168.*'             # allow users on LAN
        max_bytes_line  = 4096                      # increased limits
        max_lines_sec   = 60
        
        # Password (for PASS command) and encryption (NOT YET SUPPORTED)
        # Use ./juno mkpasswd to generated an encrypted password.
        # Accepted crypts: sha1, sha224, sha256, sha384, sha512, md5, none
        
        password        = '13fbd79c3d390e5d6585a21e11ff5ec1970cff0c'
        encryption      = 'sha1'

A user class can also set `require_account` (see
[User options](#user-options)), for example to let LAN users connect without
logging in while everyone else has to:

    [ class: lanusers ]

        extends         = 'users'
        allow_users     = '*@192.168.*'
        require_account = off                       # no account needed here

### Server classes

Example server class.

It should have `allows_servers` which matches server names. This is used for all
servers. As with users, you can define additional classes with more specific
server name masks.

```
[ class: servers ]

    # Base class for all servers

    extends         = 'default'                 # inherit from default
    allow_servers   = '*'                       # allow all servers to fit this class
    
    ping_freq       = 20                        # how often to send pings
    ping_timeout    = 300                       # seconds with no pong to drop server
    ping_warn       = 60                        # seconds to warn about pings
    
    delta_max       = 120                       # max time delta in seconds
    delta_warn      = 30                        # time delta to produce a warning
```
        
### IRC operator classes

Example IRC operator class.

These should have the `requires_oper` option present so that normal connections
can't match them. See [oper flags](oper_flags.md) and
[oper notices](oper_notices.md) for more up-to-date lists of available flags.

    [ class: locop ]

        requires_oper                               # only allow with OPER command
        extends = 'users'                           # all oper classes extend users
        
        # oper privs
        
        priv_rehash                                 # local rehash
        priv_see_invisible                          # see invisible users
        priv_see_hidden                             # see hidden servers
        priv_see_hosts                              # see real hosts
        priv_see_secret                             # see secret channels
        priv_set_permanent                          # set permanent channels
        priv_set_large_banlist                      # set large channel lists
        priv_modesync                               # use MODESYNC command
        priv_squit                                  # disconnect local uplinks
        priv_connect                                # connect local uplinks
        priv_kill                                   # kill local users
        
        # server notices
        
        noti_user_mode_unknown
        noti_channel_mode_unknown
        noti_perl_warning
        noti_exception
        noti_rehash
        noti_rehash_success
        noti_rehash_fail
        noti_new_server
        noti_server_closing
        noti_server_quit
        noti_server_burst
        noti_server_endburst
        noti_connect
        noti_connect_attempt
        noti_connect_fail
        noti_connect_success
        noti_squit
        noti_server_reintroduced
        noti_server_identifier_taken
        noti_server_protocol_warning
        noti_server_protocol_error
        noti_server_relay_insecure
        
    [ class: globop ]

        # inherits everything from locop
        # (even requires_oper and extends = 'users')
        
        extends = 'locop'                           
                                                
        priv_grehash                                # global rehash
        priv_gsquit                                 # global uplink disconnect
        priv_gconnect                               # global uplink connect
        priv_gkill                                  # kill global users
        priv_modules                                # MODLOAD, MODUNLOAD, MODRELOAD
        priv_kline                                  # set K-Lines
        priv_dline                                  # set D-Lines
        priv_resv                                   # set nick/channel reserves
        priv_list_bans                              # view global bans
        noti_kline
        noti_kline_delete
        noti_kline_expire
        noti_dline
        noti_dline_delete
        noti_dline_expire
        noti_resv
        noti_resv_delete
        noti_resv_expire
        noti_module_load
        noti_module_unload
        noti_module_reload
        noti_reload
        noti_reload_signal
        noti_update
        noti_update_fail
        noti_grant
        noti_ungrant
        
## File paths

    [ file ]

        motd = 'etc/ircd.motd.example'              # message of the day
        log  = 'var/log/ircd.log'                   # where to write logs

## SSL

    [ ssl ]

        cert        = 'etc/ssl/cert.pem'
        key         = 'etc/ssl/key.pem'
        min_version = 'TLSv1.2'                     # oldest TLS version accepted
        ciphers     = 'ECDHE+AESGCM:ECDHE+CHACHA20' # optional: TLS 1.2 cipher list
        required    = off                           # refuse plain-text clients
        localhost_exempt = on                       # but not from 127.0.0.1 or ::1

`min_version` is `TLSv1.2` (the default) or `TLSv1.3`. Anything older is
refused, by TLS listeners and by outgoing server links with `ssl = on`. A value
juno doesn't recognise is an error: TLS ports aren't opened and TLS links
aren't attempted, rather than quietly accepting older versions.

`ciphers` is an OpenSSL cipher string for TLS 1.2. Without it, the defaults of
IO::Socket::SSL are used. TLS 1.3 has only AEAD cipher suites, which this
setting doesn't change.

Both apply to TLS ports when they're opened, so changing them needs a restart
for ports that are already open.

With `required` on, a client on a plain-text port can't register: it gets an
`ERROR` telling it to reconnect with TLS, naming the `sslport`s of the listen
blocks, and is disconnected. Plain ports can stay open, so clients that land
on one find out where to go. Connections from the loopback address (bouncers
and bots on the same machine) are still let in unless `localhost_exempt` is
off. Server links aren't affected, since they share ports with clients; use
`ssl = on` in their connect blocks. Both settings take effect for the next
connection, without a restart.

## Administrative info

    [ admin ]
    
        line1 = 'John Doe'
        line2 = 'Server administrator'
        email = 'admin@example.com'

## Server options

    [ servers ]

        ping_freq       = 20                        # how often to send pings
        ping_timeout    = 300                       # seconds with no pong to drop server
        ping_warn       = 60                        # seconds to warn about pings

        delta_max       = 120                       # max time delta in seconds
        delta_warn      = 30                        # time delta to produce a warning
        
        allow_hidden    = on                        # allow servers to hide themselves

## User options

    [ users ]

        automodes       = '+ix'                     # set these modes on users at connect

        chghost_quit    = on                        # quit and rejoin on host change
        allow_uid_nick  = on                        # allow NICK 0 command
        notify_uid      = off                       # send UID to users on connect

        ping_freq       = 30                        # how often to send pings
        ping_timeout    = 120                       # seconds with no pong to drop user

        client_tag_deny = [ '*', '-typing' ]        # client-only tags to block

        oper_tag        = on                        # draft/oper tag on messages from opers

        require_account = off                       # must log in to connect

`client_tag_deny` lists [client-only message tags](ircv3.md) which aren't
relayed, by name without the `+`. `'*'` blocks all of them, and a name with a
`-` in front exempts it from `'*'`. The example above blocks every client-only
tag except `+typing`, and `[ 'typing' ]` would block just `+typing`. Blocked
tags are stripped from `PRIVMSG`, `NOTICE`, and `TAGMSG`, and a `TAGMSG` from
a local user whose tags are all blocked is dropped. The list is advertised to
clients as `CLIENTTAGDENY` in `RPL_ISUPPORT` (without duplicates or entries
that have no effect). Messages from other servers are filtered too, so use the
same list on every server. By default nothing is blocked.

`oper_tag` controls the `draft/oper` tag that clients with the
`draft/oper-tag` capability see on messages from IRC operators (see
[IRCv3](ircv3.md)):

* `off`: no tag.
* `on` (the default): the tag without a value, which says only that the sender
  is an oper, as `WHOIS` already shows.
* `'opers'`: the tag's value is the oper's account name, but only for clients
  that are opers themselves. Everyone else gets the tag without a value.
* `'all'`: the tag's value is the oper's account name, for everyone.

An oper who isn't logged in to an account always gets the tag without a value.
The value is the account rather than the oper block's name because every
server knows a user's account, including for opers on other servers and on
TS6 links, and it doesn't give away the name used with `OPER`. Each server
adds the tag to what it sends its own clients, so set it the same way on every
server.

With `require_account` on, a client can't finish connecting until it has
logged in to an account, with SASL or with
[`REGISTER`](modules.md#registration) before connecting. One that ends
registration (`CAP END`, or `NICK` and `USER` without `CAP`) without logging in
gets `FAIL * ACCOUNT_REQUIRED` and is disconnected; clients without
`standard-replies` or `draft/account-registration` get it as a notice. Users
it applies to see `draft/ACCOUNTREQUIRED` in `RPL_ISUPPORT`, as described in the
[account-registration](https://ircv3.net/specs/extensions/account-registration)
spec. A [user class](#user-classes) can set `require_account` too, which wins
over this one either way: `off` lets users matching the class connect without
an account, and `on` requires one only of them. Clients with
`draft/extended-isupport` can see the token before registering too, but only
while no class sets `require_account = off` (the class isn't known until
registration). Logging in needs a SASL agent:
the [Account](modules.md#account) module or services.

## Channel options

    [ channels ]

        automodes = '+ntqo +user +user'             # set these modes as users enter channel

        invite_must_exist           = off           # restrict INVITE to existing channels
        only_ops_invite             = off           # restrict INVITE to chanops
        resv_force_part             = on            # force users to part RESV'd channels

        client_max_modes_simple     = 46            # max simple mode count per msg
        client_max_mode_params      = 10            # max mode params per msg, MODES in RPL_ISUPPORT

        max_modes_per_line          = 5             # max modes per outgoing MODE message
        max_modes_per_server_line   = 10            # same as above, except for servers
        max_param_length            = 50            # number of characters permitted for parameters
        max_ban_length              = 195           # number of characters permitted for a ban
        max_bans                    = 100           # number of bans permitted per channel
        max_bans_large              = 500           # number of bans permitted with Channel::LargeList (+L)

### Fantasy commands

The commands present here are valid for use as
[fantasy commands](modules.md#channelfantasy). Commands that are not available
to the server are quietly ignored. This is omitted from the example
configuration.

    [ channels: fantasy ]

        kick
        topic
        part
        names
        modelist
        up                                          # any of these fantasy commands can be
        down                                        # disabled from the normal conf with:
        topicprepend                                # [ channels: fantasy ]
        topicappend                                 #      <command> = off
        mode
        eval
        lolcat

## Services options

    [ services ]

        nickserv = 'NickServ'       # nickname of nick service. used with TS6
        saslserv = 'SaslServ'       # nickname of SASL service. used by SASL
        
        saslserv_allow_reauthentication = on    # allow reauthentication?
        saslserv_max_failures = 3               # SASL failures before dropping

        # PLAIN sends the password itself, so it's only offered to clients
        # connected with TLS. Turn this off only if plaintext connections
        # can't be overheard (say, they only come from a local bouncer).
        saslserv_plain_tls_only = on

        # Failures are also counted across connections, per address (IPv6 by
        # /64) and, with the Account module, per account. Past either limit,
        # a client has to wait saslserv_backoff seconds before trying again,
        # and each failure after that doubles the wait, up to
        # saslserv_backoff_max. An account that's waiting is refused without
        # asking the identity provider, so guessing can't lock it out there.
        # Failures are forgotten after saslserv_backoff_max seconds without
        # one (past any wait). 0 turns a limit off.
        saslserv_ip_failures      = 10
        saslserv_account_failures = 5
        saslserv_backoff          = 60
        saslserv_backoff_max      = 3600

        servers = [ 'services.example.net', '*.relay' ]
                                    # TS6 servers that are services wherever
                                    # they are on the network. * and ? work.

Only services servers may send TS6 `SU` and `SVSLOGIN`, which log users in and
out. A server linked straight to this one with an IRCd that has `is_services`
on (`atheme`, `pylink`) is services already, and so is everything behind it.
Services that sit behind another server (atheme behind charybdis, or behind
another juno server) take on that server's IRCd, so list them here by name, on
every juno server they send logins through. Masks should be narrow, since any
server with a matching name is trusted with logins. Changes take effect on
`REHASH`. See [services servers](technical/proto/ts6.md#services-servers).

## Accounts

Used by the [Account](modules.md#account) module, which makes juno its own SASL
agent. Accounts can have a local password stored by juno, live in an identity
provider, or both. `PLAIN` is always offered (over TLS, unless
`saslserv_plain_tls_only` is off); the other mechanisms only if what
they need is configured.

    [ accounts ]

        # PLAIN: the account's local password, if it has one, then (if
        # ldap_url is set) an LDAP simple bind as the account. %s is the
        # account name. Without ldap_url, only local passwords are checked.
        ldap_url     = 'ldaps://127.0.0.1:636'
        ldap_bind_dn = 'uid=%s,ou=people,dc=example,dc=org'
        ldap_ca_file = '/etc/ssl/idp-ca.pem'        # if its cert isn't trusted
        ldap_verify  = on                           # verify the LDAP server's cert

        # Looking a name up before it's registered here (see below). Who to
        # look as; leave both out to look anonymously.
        ldap_search_dn       = 'uid=lookup,ou=services,dc=example,dc=org'
        ldap_search_password = 'its password'

        # Only if ldap_bind_dn isn't the account's entry: search here instead.
        ldap_search_base   = 'ou=people,dc=example,dc=org'
        ldap_search_filter = '(uid=%s)'             # %s is the account name

        # OAUTHBEARER: token introspection (RFC 7662), authenticated with a
        # confidential OAuth 2.0 client.
        oauth_introspect_url  = 'https://idp.example.org/oauth2/token/introspect'
        oauth_client_id       = 'juno'
        oauth_client_secret   = 'the client secret'
        oauth_allowed_clients = [ 'juno', 'webapp' ] # accept tokens from these clients
        oauth_account_claim   = 'username'          # which claim is the account
        oauth_strip_realm     = on                  # alice@example.org => alice

        # EXTERNAL: TLS client certificates added with CERTFP.
        certfp = on

        timeout = 10        # seconds to wait for the identity provider

        # Registration from IRC: REGISTER (draft/account-registration) and
        # NickServ REGISTER. Off unless turned on. These take effect on REHASH.
        register              = on
        register_tls_only     = on      # only over TLS
        register_per_ip       = 3       # registrations per IP address...
        register_interval     = 3600    # ...in this many seconds
        register_min_password = 8       # shortest password allowed
        register_email_req    = on      # off makes the email address optional
        register_reserved     = [ 'admin', 'root', 'staff-*' ]  # names nobody can register

        # Optional hook which creates the account in an outside directory
        # before juno stores it.
        register_url     = 'https://127.0.0.1:9450/register'
        register_secret  = 'the hook secret'   # HMAC-SHA256 key
        register_timeout = 10                  # seconds to wait for the hook

        # Days a deleted account's name can't be registered again. 0 lets
        # it be registered at once.
        delete_hold = 30

        # Days the setup code of an account an oper registered (FREGISTER)
        # works for.
        setup_code_days = 7

Account names are what the identity provider calls them, lowercased: letters,
numbers, `.`, `_` and `-`. `oauth_allowed_clients` is optional, but without it
any token the provider issued to any client is accepted. Keep this file
readable only by the user juno runs as, since it holds the client secret.

Local passwords are kept in juno's database as Argon2id hashes (or
PBKDF2-SHA256 with 600,000 iterations if `Crypt::Argon2` isn't installed),
never the passwords themselves. Hashing happens in the Account worker, so it
doesn't hold up the server.

`register_reserved` entries may use `*` and `?` wildcards and are matched
without regard to case. Besides those, anything matching `*Serv`, the
services' nicks (`saslserv` and `nickserv`) and every account listed in an
[oper block](#irc-operators) are reserved, so nobody can pose as a service or
register their way into oper. An account that already has a local
password (or was registered by an oper and is waiting to be set up), a
certificate fingerprint, or someone logged in to it can't be registered
again.

With an LDAP server or OAuth provider configured, a name also has to be
checked against that directory before it's registered here. Otherwise someone
could register a local account with the same name as a directory account and
log in as it. A name the directory has is refused with `ACCOUNT_EXISTS`, and
if the directory can't be asked, nobody is registered on a guess.

* With `ldap_url`, juno looks for the entry at `ldap_bind_dn` with the name
  filled in, since that's the one entry a login as that name binds to.
  Nothing else needs setting unless one of the cautions below applies.
* `ldap_search_base` overrides that: juno searches under that base with
  `ldap_search_filter` (`(uid=%s)` unless set) instead.
* `register_url`: the hook below is asked too, and can refuse the name. With
  an OAuth provider and no `ldap_url`, there's no way for juno to ask whether
  a name exists, so **registration is refused unless `register_url` is set**.

The lookup is made as `ldap_search_dn` if that's set, and anonymously if not.
Two cautions, because in both cases every name looks free and juno can't tell:

* **Whoever looks has to be able to see every account.** A name the directory
  hides from the lookup looks free. Many directories hide their entries from
  anonymous lookups, so check with a name you know is there. Give
  `ldap_search_dn` an account that can read names and nothing else.
* **`ldap_bind_dn` has to be the account's entry.** Some directories take a
  bind name that isn't: application-password binds, or `%s@example.org`
  style binds. A lookup there finds nothing. Set `ldap_search_base` (and
  `ldap_search_filter`) to where the accounts actually are. If `ldap_bind_dn`
  isn't a DN at all (or isn't set), registration is refused until
  `ldap_search_base` or `register_url` is set, and the log says why.

An email address is required unless `register_email_req` is off.

`register_per_ip` counts registrations that are underway or succeeded; ones
that fail don't count. Each connection can register only one account.

### Registration hook

When `register_url` is set, juno POSTs each registration to it as JSON before
storing anything, from the Account worker:

    POST /register
    Content-Type: application/json
    X-Juno-Signature: sha256=<hex HMAC-SHA256 of the body, keyed with register_secret>

    {"account":"alice","action":"register","email":"alice@example.org","ip":"127.0.0.1","server":"irc.example.org"}

`email` is `null` if none was given. The password is never sent. Check the
signature before trusting the request. The hook answers with JSON:

    {"ok": true, "message": "Finish setting up your account at https://example.org/welcome"}
    {"ok": false, "code": "ACCOUNT_EXISTS", "message": "That name is taken"}

On `"ok": true`, juno stores the password hash, logs the client in, and sends
it `message` (if any) as a notice. On `"ok": false`, `code` is sent as a
`FAIL REGISTER` code: `ACCOUNT_EXISTS`, `BAD_ACCOUNT_NAME`, `WEAK_PASSWORD`,
`UNACCEPTABLE_PASSWORD`, `INVALID_EMAIL`, `UNACCEPTABLE_EMAIL` or
`TEMPORARILY_UNAVAILABLE` (anything else becomes `TEMPORARILY_UNAVAILABLE`),
with `message` as its description. If the hook can't be reached, times out
or doesn't answer with JSON, registration fails with `TEMPORARILY_UNAVAILABLE`.
juno never falls back to registering the account locally only.

An account an oper [registers for someone](modules.md#registering-for-someone)
is sent to the hook the same way, with `ip` set to `null` and `by` saying who:
`"by":"nick (ident@host) on server"`. If logins go through a directory, the
hook's `message` is handed to the oper as the account's setup link.

When an account is [deleted](modules.md#administration), the same URL gets
a request to remove it, signed the same way:

    {"account":"alice","action":"delete","server":"irc.example.org"}

Answer `{"ok": true}` once it's gone from the directory, or `{"ok": false,
"message": "why not"}` to leave it there. The account is deleted from juno
either way, first; the hook's answer only decides what the oper is told about
the directory. **A hook must check `action`**: one written before deletion
existed would read a delete request as a registration.

## Listening

`[listen]` blocks are named by the host to listen on.

Examples below include dedicated ports for linking protocols. This is required
for all linking protocols except for JELP, which may share ports with the
client protocol.

    # all IPv4 hosts
    [ listen: 0.0.0.0 ]

        port        = [6667..6669, 7000]            # unsecured listening ports
        sslport     = [6697]                        # secure ports
        ts6port     = [7001]                        # proto-specific port
        ts6sslport  = [7002]                        # proto-specific SSL port

    # all IPv6 hosts
    [ listen: :: ]

        port    = [6667..6669, 7000]                # unsecured listening ports
        sslport = [6697]                            # secure ports

### WebSocket

`wsport` and `wssslport` listen for
[IRCv3 WebSocket](https://ircv3.net/specs/extensions/websocket) clients, such
as web clients running in a browser. `wssslport` uses the certificate in
[`[ ssl ]`](#ssl), for `wss://` URLs, and its clients are secure connections
like those on `sslport`. These ports are for clients only; servers can't link
on them.

They need the [WebSocket](modules.md#websocket) module. Without it, juno logs
a warning and doesn't open them.

    [ api ]

        WebSocket

    [ listen: 0.0.0.0 ]

        wsport    = [8080]                          # ws://
        wssslport = [8443]                          # wss://

    [ websocket ]

        # Pages allowed to connect: the Origin a browser sends, which is the
        # page's scheme, host and port (if not the default).
        # Wildcards are accepted.
        origins = [ 'https://web.example.com', 'https://*.example.org' ]

A browser always sends the page's origin, and the connection is refused
(`403 Forbidden`) unless it matches one in `origins`. With no `origins`, no
browser page can connect. Clients that aren't browsers don't send an origin and
are always allowed, since they could send any origin they liked.

Both subprotocols are supported, `binary.ircv3.net` and `text.ircv3.net`, and
the first one the client asks for is used. A client which asks for neither
still connects, and is sent text messages. Lines sent as text that aren't valid
UTF-8 have the invalid bytes replaced with `U+FFFD`. A line from a WebSocket
client is two bytes shorter than the class's `max_bytes_line` allows, since it
has no CRLF.

### Proxies

If WebSocket clients reach juno through a proxy or tunnel (Cloudflare Tunnel,
nginx, Caddy, HAProxy, ngrok and so on), they would all appear to come from the
proxy's address. A `[ proxy ]` block names a proxy juno trusts to say where the
client really connected from, in an HTTP header of the WebSocket handshake.
That address then counts for everything: hostname lookups, DNSBL, bans,
per-IP limits, connection classes, cloaks, SASL and WHOIS. Ident is skipped,
since the client didn't connect to juno itself, so the username has a `~`.

    [ proxy: cloudflared ]

        # Where the proxy connects to juno from. Addresses, wildcards, and
        # networks in CIDR notation are all accepted.
        address = [ '127.0.0.1', '::1' ]

        # The header with the client's address. The default is
        # X-Forwarded-For. Forwarded (RFC 7239) is understood too.
        header = 'CF-Connecting-IP'

        # If on, the connection is secure (+Z, 671 in WHOIS, allowed in +S
        # channels) when the proxy says the client used https or wss, in
        # X-Forwarded-Proto or the proto= of Forwarded. Use it when the proxy
        # sets that header itself and the hop from the proxy to juno can't be
        # snooped on, like localhost.
        secure = on

Only use a header that the proxy always sets itself. One it passes along from
the client unchanged would let anybody claim any address. For the
`X-Forwarded-For` and `Forwarded` lists, which proxies add to, juno reads from
the end, skipping addresses of proxies it trusts. The first one which isn't a
trusted proxy is the client. If the header is missing or isn't an address, the
proxy's own address is kept. Headers from a connection that isn't a trusted
proxy are ignored.

The block's name is just a label, used in the debug log. If an address matches
more than one block, the first by name is used, so give each proxy its own
addresses. Proxies are only trusted on `wsport` and `wssslport`, where there's
an HTTP handshake to read headers from.

Some common setups:

    # Cloudflare Tunnel, with cloudflared on the same machine pointed at
    # ws://localhost:8080. Cloudflare sets CF-Connecting-IP and
    # X-Forwarded-Proto.
    [ proxy: cloudflared ]
        address = [ '127.0.0.1', '::1' ]
        header  = 'CF-Connecting-IP'
        secure  = on

    # Cloudflare's proxy (an orange-cloud DNS record) connecting straight to
    # wssslport. address is Cloudflare's ranges, all of those listed at
    # https://www.cloudflare.com/ips/ (only a few are shown here, and the
    # list changes now and then). No secure is
    # needed: Cloudflare connects over TLS, so the connection is already
    # secure.
    [ proxy: cloudflare ]
        address = [ '173.245.48.0/20', '103.21.244.0/22', '2400:cb00::/32' ]
        header  = 'CF-Connecting-IP'

    # nginx on the same machine, with:
    #   proxy_set_header X-Forwarded-For   $proxy_add_x_forwarded_for;
    #   proxy_set_header X-Forwarded-Proto $scheme;
    # Caddy's reverse_proxy, HAProxy's "option forwardfor" and ngrok set
    # X-Forwarded-For the same way.
    [ proxy: nginx ]
        address = [ '127.0.0.1', '::1' ]
        header  = 'X-Forwarded-For'
        secure  = on

    # a proxy in another container on a Docker network
    [ proxy: docker ]
        address = [ '172.16.0.0/12' ]
        header  = 'X-Forwarded-For'

## Server uplinks

`[connect]` blocks are named by the server name.

    [ connect: server2.example.com ]

        # Address(es) to accept connection from.
        # MUST be IP addresses, not hostnames.
        # Wildcards are accepted. Any number of address allowed.

            address = ['192.168.1.\*', '127.0.0.1']

        # Outgoing port. If initiating a connection, the server will try this port.
        # Currently, this option does not affect incoming connections.

            port = 7000

        # Enable SSL connection? If so, be sure that the above port is an SSL listen
        # port and that the other server has SSL configured properly. This setting
        # is only applicable to outgoing connections which this server initiates.

            ssl = on

        # Plain text outgoing password

            send_password = 'k'

        # Incoming password and the encryption for it.
        # Accepted crypts: sha1, sha224, sha256, sha384, sha512, md5, none

            receive_password = '13fbd79c3d390e5d6585a21e11ff5ec1970cff0c'
            encryption       = 'sha1'

        # Auto connect on startup. Note that this only applies to when the server
        # is first started. To reconnect dropped connections, see auto_timer.

            #autoconnect

        # Reconnect timer. If connection drops, try again every x seconds.
        # Uncomment below if you wish to enable this feature.

            #auto_timer = 30

        # UNSAFE. With Account loaded, accounts (including password hashes,
        # emails and addresses) are only synced over links that use TLS.
        # This sends and accepts them over this link in plain text anyway.
        # Only for links that can't be snooped on, like two servers on the
        # same host. It has to be on in the connect blocks on both sides.

            #unsafe_plaintext_accounts = on

## Health endpoint

Requires the [Health](modules.md#health) module. Without a port, it doesn't
listen.

    [ health ]

        port    = 8081              # port for /health and /metrics
        address = '127.0.0.1'       # where to listen; this is the default

There's no password, so if `address` isn't a loopback address, make sure only
your monitoring can reach it. A rehash picks up a new port or address.

## IRC operators

`[oper]` blocks are named by the oper name used with the `OPER` command.

    [ oper: admin ]

        # Operator class (optional).
        # If present, the oper will receive flags and notices defined in this class
        # and all other classes from which it may inherit.

            class = 'netadmin'

        # Hostmask(s) to accept for opering.
        # These can include either hostnames or IP addresses.
        # Multiple values accepted. Wildcards accepted.

            host = ['*@*']

        # The password and encryption for it (optional if account is present).
        # Without them, the block can't be used with the OPER command.
        # Use ./juno mkpasswd to make one. Accepted crypts: argon2id, pbkdf2
        # (salted and slow; use one of these), and sha1, sha224, sha256,
        # sha384, sha512, md5, none (for old configs).

            password   = '13fbd79c3d390e5d6585a21e11ff5ec1970cff0c'
            encryption = 'sha1'

        # Accounts (optional).
        # Local users who log in to one of these accounts are opered with this
        # block, as if they had used OPER, so they need no oper password. This
        # works however they log in: SASL while connecting, SASL again later,
        # or a login from services or another server. The host option still
        # applies. Account names are case-insensitive. Logging out doesn't
        # remove oper status. If more than one block lists the account, the
        # first by name is used.

            account = ['alice']

        # Flags (optional).
        # Oper flags which are specific to this oper. These will be granted in
        # conjunction with any others that might exist from oper classes.
        # Multiple flags accepted. Wildcards NOT accepted.
        # See doc/oper_flags.md. 'all' matches all flags.

            flags = ['all']

        # Oper notice flags (optional).
        # Notice flags which are specific to this oper. These will be granted in
        # conjunction with any others that might exist from oper classes.
        # Multiple flags accepted. Wildcards not accepted. 'all' matches all flags.

            notices = ['all']
        
See above for [IRC operator classes](#irc-operator-classes).

## Command aliases

Requires Alias module.

- `$N` will be replaced with the Nth parameter;
- `$N-` will be replaced with the Nth parameter and all which follow it.

The default ones here may be outdated; see the
[default configuration](https://github.com/cooper/juno/blob/master/etc/default.conf)
for up-to-date info.

    [ aliases ]

        nickserv  = 'PRIVMSG NickServ $1-'
        chanserv  = 'PRIVMSG ChanServ $1-'
        operserv  = 'PRIVMSG OperServ $1-'
        botserv   = 'PRIVMSG BotServ $1-'
        groupserv = 'PRIVMSG GroupServ $1-'

        ns = 'PRIVMSG NickServ $1-'
        cs = 'PRIVMSG ChanServ $1-'
        os = 'PRIVMSG OperServ $1-'
        bs = 'PRIVMSG BotServ $1-'
        gs = 'PRIVMSG GroupServ $1-'

## Configuration from IRC

Requires Configuration::Set module.

`CONFSET` and `CONFDEL` store their changes in juno's database, which
overrides the configuration files. With `write_file` on, each change is also
saved to `etc/ircd.conf`. See
[Configuration::Set](modules.md#configurationset) for how the file is written.

    [ confset ]

        write_file = on     # save CONFSET changes to ircd.conf (default off)

`write_file` is only read from the configuration files, never the database,
so `CONFSET` can't turn it on.

## DNS blacklists

Requires DNSBL module.

    [ dnsbl: EFnetRBL ]

        host     = "rbl.efnetrbl.org"
        ipv4     = on
        ipv6     = off
        timeout  = 3
        duration = '1d'
        reason   = "Your host is listed on EFnet RBL. See http://efnetrbl.org/?i=%ip"

    [ dnsbl: DroneBL ]

        host     = "dnsbl.dronebl.org"
        ipv4     = on
        ipv6     = on
        timeout  = 3
        duration = '1d'
        reason   = "Your host is listed on DroneBL. See http://dronebl.org/lookup?ip=%ip"

    [ dnsbl: dan.me.uk ]

        host     = "tor.dan.me.uk"
        ipv4     = on
        ipv6     = off
        timeout  = 3
        matches  = [100]
        duration = '1d'
        reason   = "Your host is listed as a Tor node."

## IRCd definitions

These are used for linking with many types of servers. Generally you do not need
this in your configuration, unless you intend to link juno with a server that is
not supported by default.

    [ ircd: fakeIRCd ]

        fakeircd_based  = on            # for all ircds, you should include a $NAME_based
                                        # key so that this can be used as a last resort
                                        # guess for whether a certain feature is supported
                                        
        extends         = 'charybdis'   # optionally specify another IRCd definition to
                                        # inherit options from
                                        
        nicklen         = 31            # max nick length
        
        no_host_slashes = off           # '/' not permitted in hosts
        
        truncate_hosts  = 63            # truncate hosts to this length
        
        burst_topicwho  = on            # in TS6, include the 'setby' param in TB command
        
        is_services     = off           # links of this type are services, so they may
                                        # send TS6 SU and SVSLOGIN (on for atheme, pylink).
                                        # services further away go in [ services ] servers
        
    [ ircd_umodes: fakeIRCd ]
    
        # user modes in the same format as in [ modes: user ]
        service       = 'S'                         # network service                      (S)
        ssl           = 'Z'                         # using SSL                            (Z)
        deaf          = 'D'                         # does not receive channel messages    (D)
        admin         = 'a'                         # server administrator                 (a)
        wallops       = 'w'                         # receives wallops                     (w)
        cloak         = 'x' # or 'h'!               # cloaking is enabled                  (x)

    [ ircd_cmodes: fakeIRCd ]

        # channel modes in the same format as [ modes: channel ]
        mute          = [ mode_list,   'q' ]        # channel mute ban                     (q)
        free_invite   = [ mode_normal, 'g' ]        # you do not need op to invite         (g)
        forward       = [ mode_pset,   'f' ]        # forward users if they cannot enter   (f)
        free_forward  = [ mode_normal, 'F' ]        # you do not need op in forwad channel (F)
        oper_only     = [ mode_normal, 'O' ]        # you need to be an ircop to join      (O)
        join_throttle = [ mode_pset,   'j' ]        # limit join frequency N:T             (j)
        large_banlist = [ mode_normal, 'L' ]        # allow lots of entries on lists       (L)
        permanent     = [ mode_normal, 'P' ]        # do not destroy channel when empty    (P)
        no_forward    = [ mode_normal, 'Q' ]        # do not forward users to this channel (Q)
        strip_colors  = [ mode_normal, 'c' ]        # strip mIRC color codes from messages (c)
        op_moderated  = [ mode_normal, 'z' ]        # send blocked messages to channel ops (z)
        
        
    [ ircd_prefixes: elemental ]

        # channel prefixes in the same format as [ prefixes ]
        owner  = [ 'y', '~',  2 ]                   # channel owner                        (y)
        admin  = [ 'a', '!',  1 ]                   # channel administrator                (a)
        op     = [ 'o', '@',  0 ]                   # channel operator                     (o)
        halfop = [ 'h', '%', -1 ]                   # channel half-operator                (h)
        voice  = [ 'v', '+', -2 ]                   # voiced channel member                (v)
