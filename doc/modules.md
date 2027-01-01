# Modules

This is a complete list of the official modules packaged with the
juno repository. juno consists of
[under 30 lines](https://github.com/cooper/juno/blob/master/bin/ircd)
of standalone code. The
entire remainder consists of reloadable modules, all but [one](#ircd) of which
are optional.

Module                                              | Provides
---------------------------                         | ----------------------------
[ircd](#ircd)                                       | IRC objects and socket management
[Core](#core)                                       | Core IRC client protocol
[Resolve](#resolve)                                 | Hostname resolution
[Ident](#ident)                                     | Ident resolution
[Cloak](#cloak)                                     | Hostname cloaking
[Alias](#alias)                                     | Command aliases
[SASL](#sasl)                                       | Simple Authentication and Security Layer
[Account](#account)                                 | Built-in account services backed by an identity provider
[JELP](#jelp)                                       | Juno Extensible Linking Protocol
[TS6](#ts6)                                         | TS6 server linking protocol
[Channel::Access](#channelaccess)                   | Built-in channel access list (+A)
[Channel::Fantasy](#channelfantasy)                 | Channel fantasy commands
[Channel::Forward](#channelforward)                 | Channel forwarding (+f, +F, +Q)
[Channel::Invite](#channelinvite)                   | Channel invitations (`INVITE`, +i, +I, +g)
[Channel::JoinThrottle](#channeljointhrottle)       | Channel join throttle (+j)
[Channel::Key](#channelkey)                         | Channel keyword (+k)
[Channel::Knock](#channelknock)                     | Channel knocking (`KNOCK`)
[Channel::LargeList](#channellargelist)             | Channel list mode limit increase (+L)
[Channel::Limit](#channellimit)                     | Channel user limit (+l)
[Channel::ModeSync](#channelmodesync)               | Channel mode synchronization (`MODESYNC`)
[Channel::Mute](#channelmute)                       | Channel mutes (+Z)
[Channel::NoColor](#channelnocolor)                 | Channel message color stripping (+c)
[Channel::OperOnly](#channeloperonly)               | Channel oper-only restriction (+O)
[Channel::OpModerate](#channelopmoderate)           | Channel op moderation (+z)
[Channel::Permanent](#channelpermanent)             | Channel permanence (+P)
[Channel::RegisteredOnly](#channelregisteredonly)   | Channel registered only restriction (+r)
[Channel::Secret](#channelsecret)                   | Channel secret and private (+s, +p)
[Channel::SSLOnly](#channelsslonly)                 | Channel SSL-only restriction (+S)
[Channel::TopicAdditions](#channeltopicadditions)   | Channel topic extras (`TOPICPREPEND`, `TOPICAPPEND`)
[Ban](#ban)                                         | Global netban interface (`BANS`)
[Ban::Dline](#bandline)                             | D-Lines: bans on IP addresses (`DLINE`, `UNDLINE`)
[Ban::Kline](#bankline)                             | K-Lines: bans on user masks (`KLINE`, `UNKLINE`)
[Ban::Resv](#banresv)                               | Reserves: bans on nickname masks and channels (`RESV`, `UNRESV`)
[Configuration::Set](#configurationset)             | Manage configuration from IRC (`CONFGET`, `CONFSET`)
[Eval](#eval)                                       | Evaluate Perl code from IRC (`EVAL`)
[Git](#git)                                         | Manage Git repository from IRC (`UPDATE`, `CHECKOUT`)
[Grant](#grant)                                     | Manage oper privileges from IRC (`GRANT`, `UNGRANT`)
[Health](#health)                                   | Health and metrics endpoint for monitoring
[Modules](#modules-1)                               | Manage modules from IRC (`MODLOAD`, `MODUNLOAD`, `MODRELOAD`, `MODULES`)
[Monitor](#monitor)                                 | Client availability notifications (`MONITOR`)
[ReadMarker](#readmarker)                           | IRCv3 read markers (`MARKREAD`)
[Reload](#reload)                                   | Reload the entire server code from IRC (`RELOAD`)
[Setname](#setname)                                 | IRCv3 SETNAME extension (`SETNAME`)
[Redact](#redact)                                   | IRCv3 message redaction, draft (`REDACT`)
[DNSBL](#dnsbl)                                     | Built-in DNS blacklist checking
[LOLCAT](#lolcat)                                   | SPEEK LIEK A LOLCATZ (`LOLCAT`)
[Utf8Only](#utf8only)                               | Enforces UTF-8 encoding on the network
[WebSocket](#websocket)                             | IRCv3 WebSocket transport for web clients

# Essentials

This category includes the barebones of the IRC server.

## ircd

The __ircd__ module does not have to be explicitly loaded from the
configuration. It is the one and only module which is loaded directly from the
executable `bin/ircd`.

This module contains the barebones of the IRC server. It does not provide any
commands or modes but only the most basic object structures and
socket/data transmission code.

__Submodules__ (all of which are automatically loaded)
* __channel__ - channel object and basic channel operations.
* __connection__ - connection object.
* __message__ - an object which represents an IRC message.
* __pool__ - singleton object which manages all IRC objects.
* __server__ - object representing an IRC server.
* __user__ - object representing an IRC user.
* __utils__ - useful utility functions used throughout the IRCd.

## Core

The set of Core modules includes all of the essential commands, modes, and
other features needed for the most basic configuration of an IRC server.

The primary __Core__ module itself does not provide any functionality. However,
it depends on several other core modules, providing a convenient way to load all
of these essential modules at once.

* __Core::ChannelModes__ - provides RFC/most basic channel modes.
* __Core::Matchers__ - provides basic RFC hostmask matching functionality,
  plus these extended masks, which work anywhere a mask does (bans, exceptions,
  the access list, etc.):
    * `$o` - any IRC operator.
    * `$o:flag` - an IRC operator with the given oper flag.
    * `$r` - any user logged in to an account.
    * `$r:account` - a user logged in to a matching account. Wildcards work,
      and the account name is compared using the server's casemapping.
* __Core::OperNotices__ - includes essential server notice formats.
* __Core::RegistrationCommands__ - essential user registration commands.
* __Core::UserCommands__ - essential user commands.
* __Core::UserModes__ - provides RFC/most basic user modes.
* __Core::UserNumerics__ - essential user numerics.

__Bases__ are modules which provide programming interfaces for adding commands,
modes, and other features. While they are not technically part of the Core
module namespace, most are dependencies of at least one core module.

* __Base::AddUser__ - virtual user interface.
* __Base::Capabilities__ - IRCv3 capability support.
* __Base::ChannelModes__ - channel mode support.
* __Base::Matchers__ - user mask matching support.
* __Base::OperNotices__ - server notice registration support.
* __Base::RegistrationCommands__ - registration command support.
* __Base::UserCommands__ - user command support.
* __Base::UserNumerics__ - numeric registration support.

# Basics

This category includes almost-essential modules.

## Resolve

The __Resolve__ module provides asynchronous hostname resolving using the
system's buit-in resolving mechanisms.

## Ident

The __Ident__ module implements a client of the Ident protocol within the
IRC server. Upon the connection of a user, the server will attempt to identify
the user.

## Cloak

The __Cloak__ module provides a programming interface for user host cloaking.
Each cloaking implementation is a submodule of the main Cloak module. Currently
only one implementation exists: Cloak::Charybdis. This submodule provides a
[charybdis](https://github.com/charybdis-ircd/charybdis)-compatible cloaking
schema.

As submodules cannot be loaded directly, a configuration option will determine
the preferred cloaking schema as new implementations become available. Currently
the Cloak module is hard-coded to load Cloak::Charybdis, so no configuration is
needed beyond enabling the Cloak module.

## Alias

The __Alias__ module provides user command aliases. The module reads from the
`[aliases]` configuration block and registers user commands for each of them.

In these definitions, parameters are represented by `$N` (the Nth parameter)
and `$N-` (the Nth parameter and all which follow it).

Below is an excerpt of the default alias configuration.

```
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
```

## SASL

The **SASL** module provides Simple Authentication and Security Layer
support through external services.

Each server-to-server protocol SASL implementation exists in the form of a
submodule.

__Submodules__ (loaded automatically as needed)
* __SASL::JELP__ - provides the JELP SASL implementation.
* __SASL::TS6__ - provides the TS6 SASL implementation.

Clients authenticate via SASL using the **`AUTHENTICATE`** command. This
command is only available to clients that have enabled the `sasl` capability.

```
AUTHENTICATE <mechanism>
```
```
AUTHENTICATE <data>
```
* __mechanism__ - the authentication method to be used.
* __data__ - some data to transmit to the SASL agent.

Example session:
```
S: :k.notroll.net NOTICE * :*** Looking up your hostname...
S: :k.notroll.net NOTICE * :*** Checking ident...
S: :k.notroll.net NOTICE * :*** Couldn't resolve your hostname
S: :k.notroll.net NOTICE * :*** No ident response
C: CAP LS 302
C: NICK mitch
C: USER mitch * * :mitch
S: :k.notroll.net CAP * LS :away-notify chghost sasl userhost-in-names
C: CAP REQ :sasl
S: :k.notroll.net CAP * ACK :sasl
C: AUTHENTICATE PLAIN
S: AUTHENTICATE +
C: AUTHENTICATE amlsbGVzAGppbGxlcwBzZXNhbWU=
S: :k.notroll.net 900 mitch mitch!mitch@notroll.net mitch :You are now logged in as mitch
S: :k.notroll.net 903 mitch :SASL authentication successful
C: CAP END
S: :k.notroll.net 001 mitch :Welcome to the NoTrollPLzNet IRC Network mitch
```

[SASL reauthentication](http://ircv3.net/specs/extensions/sasl-3.2.html#sasl-reauthentication)
is also supported.

The mechanisms themselves are implemented by services, and juno relays any of
them (`PLAIN`, `EXTERNAL`, `SCRAM-SHA-*`, `ECDSA-NIST256P-CHALLENGE`, ...).
When services send their mechanism list, it becomes the value of the `sasl`
capability, and juno rejects other mechanisms with `RPL_SASLMECHS`. For
`EXTERNAL`, clients connected with TLS can present a certificate; juno sends its
SHA-256 fingerprint to services. See [IRCv3](ircv3.md#notes) for details.

`PLAIN` is only offered to clients connected with TLS, unless
`saslserv_plain_tls_only` is off: other clients don't see it in the `sasl`
value, and are refused with `RPL_SASLMECHS` if they try it. Failed logins are
limited per address across connections, with a backoff, and with the Account
module, per account too. See [`[ services ]`](config.md#services-options).

## Account

The **Account** module makes juno its own SASL agent, so the network needs no
separate services for logging in. An account can have a local password, stored
by juno as a slow hash; it can live in an identity provider, so people log in to
IRC with the same account as everything else; or both. With no provider
configured at all, local passwords are all it needs.

Mechanism       | Checked by
--------------- | -----------------------------------------------------------
`PLAIN`         | the account's local password, then, if `ldap_url` is set, an LDAP simple bind as the account. With a provider that supports per-application passwords, use one of those, so the account's real credentials never touch IRC.
`OAUTHBEARER`   | [RFC 7628](https://www.rfc-editor.org/rfc/rfc7628). The bearer token is checked with the provider's token introspection endpoint ([RFC 7662](https://www.rfc-editor.org/rfc/rfc7662)), so a client that already has a token from the provider logs in without a password.
`EXTERNAL`      | the TLS client certificate's fingerprint, if the account has added it with `CERTFP`.

`PLAIN` is always offered (over TLS; see above); the others only if they're configured. They become the value
of the `sasl` capability. `SCRAM-*` can't be offered: it needs a verifier for
each password, which the provider doesn't hand out.

Load Account on **every** juno server. Each one keeps its own copy of the
accounts (passwords, emails, certificates and deletions), and JELP keeps the
copies in sync, the way it does for bans
([`ACCT`, `ACCTIDK`, `ACCTINFO`, `ACCTDEL`](technical/proto/jelp.md#acct)).
Every server then serves its own clients, and accounts keep working on both
sides of a netsplit. When the two sides come back together, the newest change
to an account wins, a deletion wins over a record that hasn't changed since,
and if a name was registered on both sides, the older registration wins and
anyone logged in to the other one is logged out. Like bans, this trusts the
servers' clocks. A juno server without Account relays account data between
servers that have it ([relaying](technical/proto/jelp.md#relaying)), but its
own clients can't log in. Older juno versions don't relay it.

Password hashes, emails and registration addresses are sent across links, so
**account data only goes over links that use TLS**. Over a plaintext link
nothing is sent or accepted, and opers get an `account_no_sync` notice
(`server_relay_insecure` on a server relaying without Account). To allow it
anyway, for example between two servers on the same host, put
`unsafe_plaintext_accounts = on` in the `[ connect ]` block on both sides.

The agent is a virtual user, named by `saslserv` in `[ services ]`
(`SaslServ` by default), with user mode `+S`. Each server running Account has
its own, and so does NickServ. Other juno servers never hear about them: on a
server without Account they don't exist. TS6 servers do see them, and reach
them with `ENCAP SASL` exactly as they would Atheme. Logins are applied and
propagated like any other (`SU`/`LOGIN`, and the account in `UID`/`EUID`), and
a TS6 client's server is told the account with `SVSLOGIN`. A charybdis or
solanum server only accepts `SVSLOGIN` and `SU` from servers in its
`service {}` block, so the juno server it's linked to must be listed there.
juno has the same rule for TS6 links: another juno server linked to it over
TS6 (rather than JELP) only accepts them if that link's `ircd` has
[`is_services`](technical/proto/ts6.md#services-servers) on, or if the Account
server's name is listed in its `[ services ] servers`.

Don't load Account on a network that also has services providing SASL, and
link a TS6 network to only one juno server running Account, or it sees more
than one SaslServ. Checking credentials happens in a separate worker process,
so a slow provider never holds up the server. Identity provider settings
(`[ accounts ]`) belong in every server's configuration.

```
CERTFP [LIST]
CERTFP ADD [fingerprint]
CERTFP DEL <fingerprint>
```
Lists, adds or removes the TLS certificate fingerprints that log in to your
account with `EXTERNAL`. Without a fingerprint, `ADD` adds the certificate
you're connected with. You must be logged in. Fingerprints are synced to every
server running Account.

### Registration

With `register = on`, people can create accounts from IRC. Clients that support
[`draft/account-registration`](https://ircv3.net/specs/extensions/account-registration)
see the capability, with the value
`before-connect,custom-account-name,min-password-length=8` (plus
`email-required` if configured), and use:

```
REGISTER {<account> | *} {<email> | *} <password>
```
`*` for the account means the current nick. It works before or after
connection registration. On success the reply is `REGISTER SUCCESS`, and the
client is logged in just as with SASL, so oper-by-account and everything else
that keys off the account applies right away. Failures are the spec's
`FAIL REGISTER` codes. Registrations complete immediately, so `VERIFY` always
answers `FAIL VERIFY INVALID_CODE`.

Other clients can message **NickServ**, a virtual user juno creates (named by
`nickserv` in `[ services ]`) when no one else has the nick:

```
/msg NickServ REGISTER <password> [email]
/msg NickServ SET PASSWORD <password>
```
`REGISTER` registers an account named for your nick and logs you in. The
email address is required unless `register_email_req` is off. A password can
have spaces when no email is given; NickServ won't guess where a password with
spaces ends and an email begins, so for both, use
`REGISTER * <email> :<password>`.
`SET PASSWORD` sets the local password of the account you're logged in to,
taking the rest of the line as the password.
For an account that lives in LDAP, that adds a local IRC password alongside
the directory one; both work.

Registration only works over TLS unless `register_tls_only` is off, once per
connection, and a limited number of times per IP address, counted across the
network (registrations are synced with the address they came from). With `register_url`
set, each registration is first sent to a hook which can create the account
in an outside directory, or refuse it; see
[registration hook](config.md#registration-hook).

### Administration

Opers with the [`accounts`](oper_flags.md#accounts) flag can list, look up
and delete accounts on any server running Account, with a command or through
NickServ:

```
ACCOUNTS [LIST [mask]]          /msg NickServ LIST [mask]
ACCOUNTS SHOW <account>         /msg NickServ INFO <account>
ACCOUNTS DELETE <account>       /msg NickServ DROP <account>
```
Replies are notices. `LIST` shows the accounts whose names match the mask
(`*` and `?` wildcards; everything without one), with how each can log in: a
local password, certificates, or the directory. Only accounts with a password
or certificate here are known to juno, so one that's only in the directory is
listed only while someone is logged in to it. At most 100 are shown.

`SHOW` gives when the account was registered and from which address, its
email address, its certificates, whether the directory has it (when names can
be looked up there), who's logged in to it and from which servers, and which
of this server's oper blocks name it.

`DELETE` removes the account's local password and certificates and logs out
everyone logged in to it, on every server. Someone opered by logging in to it
stops being an oper. With `register_url` set, the hook is asked to remove it
from the directory too (see [registration hook](config.md#registration-hook)),
and the reply says whether it did. Without a hook, an account that's also in
the directory is left there and can still log in, and the reply says so.

An account's owner can delete their own, while logged in to it:

```
/msg NickServ DROP <account> <password>
```

Every use is an [oper notice](oper_notices.md#accounts), and so is logged:
who listed, looked up or deleted what, and wrong passwords given to `DROP`.

What's left behind:

* **The name is held back.** A deleted name can't be registered again for
  `delete_hold` days (30 by default), so nobody can register it and step into
  channel access lists that still name it.
* **Channel access entries** (`+A`) that name the account are left alone.
  They're the channel's, and the hold gives its operators time to remove them.
* **Servers that were split** when the account was deleted still have their
  clients logged in to it. When such a server links again, those clients are
  logged out. Someone who logs in to the name again through the directory
  takes it off the deleted list, so they aren't logged out on later links.

### Registering for someone

Opers with the [`fregister`](oper_flags.md#fregister) flag can register an
account for someone who can't (their client can't, or registration is off),
or to reserve a name for a bot or a service, on any server running Account,
with a command or through NickServ:

```
FREGISTER <account> [email]     /msg NickServ FREGISTER <account> [email]
```
It works whether or not `register` is on, and doesn't count toward
`register_per_ip`. Otherwise the name goes through the same checks as
`REGISTER`: the name rules, the reserved names, names deleted within
`delete_hold` days, the directory and the registration hook. The
[`fregister_reserved`](oper_flags.md#fregister_reserved) flag lets an oper
take reserved and recently deleted names too. Nothing lets an oper take a
name an oper block gives oper to, since whoever got it would be an oper, or a
name the directory has.

The oper doesn't choose a password. Instead, the reply has a one-time setup
code for the oper to hand on, and the account's owner sets a password with it:

```
/msg NickServ SETPASS <account> <setup code> <password>
```
That sets the account's local password and logs them in. The code works
once, on any server running Account, for `setup_code_days` days (7 by
default). Until it's used, nobody can
log in to the account, and `ACCOUNTS LIST` shows it as `not set up, setup code
pending` (or `expired`). `FREGISTER` on an account that was registered this
way and never set up gives it a new code, and the old one stops working.

With `register_url` set, the hook is asked first, as for any registration; its
request has `"ip": null` and `"by"`, the oper who asked (see
[registration hook](config.md#registration-hook)). Its message goes to the
oper. If logins go through a directory (`ldap_url` or an OAuth provider) and
the hook answered with a message, that's taken to be the account's setup
link and there's no setup code: the account is set up in the directory. With
no directory to log in through, there's a setup code as well.

It doesn't log anyone in to the account: its owner is logged in once they've
set a password. Every use is an [oper notice](oper_notices.md#accounts), and
so is logged, as is each account being set up; codes and passwords never are.

See [`[ accounts ]`](config.md#accounts) for the configuration.

## JELP

The set of __JELP__ modules comprise the Juno Extensible Linking protocol
implementation. This is the preferred protocol to be used when linking juno
to other instances of juno.

The primary JELP module itself does not provide any functionality. However,
it depends on several other modules, providing a convenient way to load the
entire JELP implementation at once.

* __JELP::Base__ - provides the programming interfaces for registering JELP
  commands. This is a dependency of all modules which transmit data via JELP.
* __JELP::Incoming__ - provides handlers for the standard set of JELP commands.
* __JELP::Outgoing__ - provides outgoing command constructors for the standard
  set of JELP commands.
* __JELP::Registration__ - provides essential JELP registration commands.

## TS6

The set of TS6 modules comprise the TS6 linking protocol implementation. These
modules allow juno to establish connections with IRC servers running
different software, as well as many IRC services packages.

When linking juno to other instances of juno, the Juno Extensible
Linking Protocol (JELP) is preferred over TS6.

The primary __TS6__ module itself does not provide any functionality. However,
it depends on several other modules, providing a convenient way to load the
entire TS6 implementation at once.

juno's TS6 implementation is [thoroughly documented](ts6.md).

* __TS6::Base__ - provides the programming interfaces for registering TS6
  commands. This is a dependency of all modules which transmit data via TS6.
* __TS6::Incoming__ - provides handlers for the standard set of TS6 commands.
* __TS6::Outgoing__ - provides outgoing command constructors for the standard
  set of TS6 commands.
* __TS6::Registration__ - provides essential TS6 registration commands.
* __TS6::Utils__ - includes a number of utilities used throughout the TS6
  implementation, particularly for the translation of internal identifiers to
  those in the TS format.

# Channel features

This category includes modules providing optional channel features.

## Channel::Access

__Channel::Access__ provides a channel access list mode (+A). This is
particularly useful in the absence of an external service package. It also
provides built-in `UP` and `DOWN` commands.


To automatically set mode `o` on any user matching the mask `*!*@google.com`
```
MODE #googleplex +A o:*!*@google.com
```

To view the channel access list
```
MODE #googleplex A
```

There is no requirement that masks in the access list are in the standard IRC
POSIX-like format. They can also include any extmasks or other user matchers
provided by modules. For example the following example utilizes the `$r`
extmask to auto-owner any users logged in to the account `mitch`.

```
MODE #k +A q:$r:mitch
```

**`UP`** grants you all the permissions that apply to you
```
UP <channel>
```
* __channel__: the channel to apply your status modes in.

**`DOWN`** removes all of your channel privileges.
```
DOWN <channel>
```
* __channel__: the channel where your status modes will be removed.

## Channel::Fantasy

__Channel::Fantasy__ allows channel-related user commands to be used as fantasy
commands. Fantasy commands are sent as normal PRIVMSGs to the channel prefixed
with the exclamation point (`!`).

```
<mad> !kick GL
* GL (GLolol@overdrivenetworks.com) has been kicked from #k by mad
<mad> !part
* mad (mitch@test) has left #k
```

Fantasy support is enabled and disabled on a per-command basis with the
`[channels: fantasy]` configuration block. The default set of commands which
support fantasy are as follows:

```
[ channels: fantasy ]

    kick
    topic
    part
    names
    modelist
    up
    down
    topicprepend
    topicappend
    mode
    eval
    lolcat
```

This list is in `default.conf` which should not be edited by users. To enable
or disable specific fantasy commands, add your own `[channels: fantasy]` block
to `ircd.conf`. Use the form `command = off` to explicitly disable a
fantasy command.

## Channel::Forward

__Channel::Forward__ provides a channel forward mode (+f). This allows
chanops to specify another channel to where users will be forwarded upon
failure to join the original channel.


In order to set a channel as the forward target of another, you must be an
op in _both_ channels. This prevents unwanted overflow.

The free forward mode (+F) allows non-ops to set the channel as a forward
target of another channel. The no forward mode (+Q) disallows forwarding
to the channel regardless of any other factors.

Scenarios where one may be forwarded to another channel are when the channel
limit has been reached, the user is banned, or the channel is invite-only while
the user does not have a pending invitation.

## Channel::Invite

__Channel::Invite__ adds invite only (+i), free invite (+g), and invite
exception (+I) channel modes. It also adds the **INVITE** user command.

```
INVITE <nick> <channel>
```
* __nick__ - the nickname of the user you wish to invite.
* __channel__ - the channel to which the user will be invited.

If a channel is marked as invite-only, users cannot join without an invitation
initiated by the INVITE command. An exception to this is if a mask matching the
user is in the invite exception list.

In order to use the INVITE command, a user has to have basic status in a channel
(typically halfop or higher). If free invite is enabled, however, any user can
use the INVITE command.

Note that, in addition to politely asking a user to join, invitations can also
override certain restrictions which could have otherwise prevented a user from
joining such as user limit (+l), keyword (+k), and join throttle (+j).

The module provides the IRCv3
[`invite-notify`](https://ircv3.net/specs/extensions/invite-notify)
capability. Members of the channel with this capability who could invite users
themselves are told about invitations. Only members on the invited user's server
are told.

## Channel::JoinThrottle

__Channel::JoinThrottle__ adds a channel join rate limit (+j).

The format for the mode is `joins:period` or `joins:period:locktime`.
* __joins__: the max number of joins that can occur in _period_ seconds.
* __period__: the amount of time, in seconds, in which _joins_ joins can occur.
* __locktime__: _optional_, how long, in seconds, to lock the channel when
  the throttle is activated. defaults to 60 seconds.

Example which locks the channel for one minute if more than 5 joins occur
within a ten-second time lapse.
```
MODE #k +j 5:10
```

Example which locks the channel for 30 seconds if more than 3 joins occur
within a five-second time lapse.
```
MODE #k +j 3:5:30
```

## Channel::Key

__Channel::Key__ adds channel keyword (+k) support.

When a channel keyword is set, users cannot join without providing the keyword
as a parameter to the `JOIN` command.

```
JOIN <channel> [<keyword>]
```

An invitation to the channel permits the user to join without the keyword.

## Channel::Knock

__Channel::Knock__ allows users to "knock" on restricted channels. This
notifies chanops that the user would appreciate an invitation.

The **KNOCK** command can be used on channels with any of these modes:
invite only (+i), keyword (+k), user limit (+l). However, if the channel is
private (+p), knocking is never permitted.
```
KNOCK <channel>
```
* __channel__ - the channel you would like an invitation to.


## Channel::LargeList

__Channel::LargeList__ adds support for large lists (+L).

It increases the maximum number of entries for list modes to the value set by
[`channels:max_list_entries_large`](config.md#channel-options).

This mode can only be set by IRC operators with the
[`set_large_banlist`](oper_flags.md#set_large_banlist) flag.

## Channel::Limit

__Channel::Limit__ adds channel user limit (+l) support.

When a limit is set, users cannot join if the channel is at capacity. An
invitation to the channel can override this.

## Channel::ModeSync

__Channel::ModeSync__ offers improved channel mode synchronization.

Because mode
handling functionality is provided by modules, the IRCd cannot queue modes for
modules that might be loaded in the future. MODESYNC solves this problem by
providing a means of negotiation when new channel modes are dynamically
introduced to a server.

This module will seamlessly keep channel modes in sync globally upon the loading
and unloading of modules which add additional modes.

The module also adds the **MODESYNC** user command which can be used to force a
mode synchronization in the rare case of a desync. This requires the `modesync`
oper flag.
```
MODESYNC <channel>
```
* __channel__ - the channel where a desync was spotted.

See [issue #63](https://github.com/cooper/juno/issues/63) for more information
on MODESYNC.

## Channel::Mute

__Channel::Mute__ adds a muteban channel mode (+Z).

Mutebans do not prevent users from joining the channel, but they do stop them
from sending PRIVMSGs and NOTICEs to the channel. Like normal bans, mutebans
can be overridden with voice or higher status.

To add a mask to the mute list
```
MODE #apple +Z bill!*@microsoft.com
```

To view the channel mute list
```
MODE #apple Z
```

## Channel::NoColor

__Channel::NoColor__ adds a channel mode which strips messages of mIRC color
codes (+c).

PRIVMSG and NOTICE messages containing mIRC color codes are not blocked when
this mode is enabled. Instead, the text is sent unformatted to other users in
the channel.

## Channel::OperOnly

__Channel::OperOnly__ adds a channel mode to prevent normal users from joining
channels marked as oper-only (+O). Channels marked as oper-only can only be
joined by IRC operators.

Moreover, this mode can only be set by IRC operators.

## Channel::OpModerate

__Channel::OpModerate__ adds a channel mode which, if enabled, allows channel
operators to see PRIVMSG and NOTICE messages which would have otherwise been
blocked (+z).

This applies to mutebans, regular bans, channel moderation, and almost any other
condition which may have prevented a user from messaging the channel. When
this mode is enabled, the user sending the blocked message will NOT receive
an error reply to notify them that their message was blocked.

Only channel operators see the messages which would have been blocked. Other
users in the channel still cannot.

## Channel::Permanent

__Channel::Permanent__ provides a channel mode to mark channels as permanent
(+P).

If this mode is enabled, the channel and all of its metadata will be retained
even after the last user leaves. Normally channels are fully disposed of when
their names list becomes empty, but this mode prevents that from happening.

Permanent channels are also kept in the database (in the `permanent_channels`
table), so they come back when the server restarts, even with no one in them.
What is kept is the channel's time, its modes (but not who had status), with
who set each ban or other list entry and when, and its topic. A channel stops
being kept when it loses +P. A stored mode whose module isn't loaded when the
server starts is left off until the next change to that channel.

This mode can only be set by IRC operators with the
[`set_permanent`](oper_flags.md#set_permanent) flag.

## Channel::RegisteredOnly

__Channel::RegisteredOnly__ adds a channel mode to prevent unregistered users
from joining a channel marked as registered-only (+r).

This may be useful as an alternative to invite-only (+i) to prevent spambots
from entering the channel while still allowing verified users to join. As such,
an invitation allows unregistered users to join.

Users may be marked as registered by logging into IRC services. Without some
form of IRC services in use, this mode is probably useless.

## Channel::Secret

__Channel::Secret__ provides two channel modes for making channels more obscure:
secret (+s) and private (+p).

While these modes are similar, they do have minor differences. Both prevent
the channel from appearing in the LIST and NAMES commands for users which are
not in the channel being queried. However, only secret hides the channel from
WHOIS queries. Finally, private channels cannot be KNOCKed on, while secret ones
can.

|         | Show in LIST? | Show in NAMES? | Show in WHOIS? | Allow KNOCK? |
|---------|---------------|----------------|----------------|--------------|
| Secret  | No            | No             | No             | Yes          |
| Private | No            | No             | Yes            | No           |

See [issue #34](https://github.com/cooper/juno/issues/34) for more info.

## Channel::SSLOnly

__Channel::SSLOnly__ adds a channel mode which prevents users that did not
connect to the IRC server via a secure protocol from joining channels marked
as SSL-only (+z).

This may be considered useful if the contents of the channel are confidential
and you paranoid about raw network traffic sniffing. Note however that most IRC
networks use self-signed certificates which require users to set their clients
to not care to verify certificate authenticity. This would allow for
man-in-the-middle attacks.

## Channel::TopicAdditions

__Channel::TopicAdditions__ provides two user commands,
TOPICPREPEND and TOPICAPPEND, which make it easier to add new segments to the
channel topic.

These commands are offered by some external services packages, so the module is
often not useful when other services are present. It was created back when
juno did not support external services packages and relied on internal account
management in conjunction with the Channel::Access module.

**`TOPICPREPEND`** adds a new segment to the beginning of the topic.
```
TOPICPREPEND <channel> :<text>
```
* __channel__ - the channel whose topic will be updated.
* __text__ - the text which will be prepended to the existing topic.

Likewise, **`TOPICAPPEND`** adds a new segment to the end of the topic.
```
TOPICAPPEND <channel> :<text>
```
* __channel__ - the channel whose topic will be updated.
* __text__ - the text which will be appended to the existing topic.

# Global ban support

This category includes modules providing or extending juno's network-wide
ban support.

## Ban

The __Ban__ module itself does not provide any type of ban. However, it provides
the common framework used for all global network bans. This includes the
programming interfaces for registering ban types, dealing with ban propagation,
expiring bans, and more.

The current Ban implementation is a major improvement over previous ones. It
allows modules to very easily add new types of bans with only a few lines of
code. Bans are represented by Ban::Info objects.

This module does provide one user command, **`BANS`**, which lists all global
bans or bans of the specified type. Its use requires the
[`list_bans`](oper_flags.md#list_bans) flag.

## Ban::Dline

__Ban::Dline__ adds global D-Line support.

D-Lines are a type of kill ban enforced on connections as soon as they are
established. Unlike K-Lines, D-Lines can be enforced before the hostname
and ident resolution processes are complete.

D-Lines are applied to IP address masks. They can be complete IP addresses or
partial addresses with POSIX-style wildcards; e.g. `123.456.789.*`.

Ban::Dline adds the DLINE and UNDLINE commands, both which require the
[`dline`](oper_flags.md#dline) oper flag.

**`DLINE`** adds a D-Line.
```
DLINE <duration> <ip> <reason>
```
* __ip__ - the IP address to deny connections from. wildcards accepted.
* __duration__ - how long until the ban expires. `0` for permanent.
* __reason__ - a comment to display to users that justifies the ban.

**`UNDLINE`** removes a D-Line.
```
UNDLINE <ip>
```
* __ip__ - the IP address or mask to unban.

## Ban::Kline

__Ban::Kline__ adds global K-Line support.

K-Lines are a type of kill ban enforced on users upon registration.

K-Lines are applied to `user@host` masks. They can be complete masks or
partial masks with POSIX-style wildcards; e.g. `*@microsoft.com`.

Ban::Kline adds the KLINE and UNKLINE commands, both which require the
[`kline`](oper_flags.md#kline) oper flag.

**`KLINE`** adds a K-Line.
```
KLINE <duration> <mask> <reason>
```
* __mask__ - the `user@host` mask to deny users from. wildcards accepted.
* __duration__ - how long until the ban expires. `0` for permanent.
* __reason__ - a comment to display to users that justifies the ban.

**`UNKLINE`** removes a K-Line.
```
UNKLINE <mask>
```
* __mask__ - the `user@host` mask to unban.

## Ban::Resv

__Ban::Resv__ adds global channel and nickname reservation support.

Unlike other ban types, reserves do not prevent connections to the server.
Instead, they are used to prohibit nicknames or channel names. Reserves can be
applied to complete channel names or nickname masks; e.g. `bill*` or `#sex`.

Ban::Resv adds the RESV and UNRESV commands, both which require the
[`resv`](oper_flags.md#resv) oper flag.

**`RESV`** adds a reserve.
```
RESV <duration> <mask> <reason>
```
* __mask__ - an absolute channel name or nickname mask to reserve. wildcards are
  accepted for nickname masks only.
* __duration__ - how long until the reserve expires. `0` for permanent.
* __reason__ - a comment that justifies the reserve.

**`UNRESV`** removes a reserve.
```
UNRESV <mask>
```
* __mask__ - an absolute channel name or nickname mask to unreserve. wildcards
  are accepted for nickname masks only.

# Server management

This category includes modules that make it easier for server administrators to
manage an IRC server or network.

## Configuration::Set

__Configuration::Set__ allows IRC operators to view and modify the server
configuration directly from IRC.

Each configuration option can located using the form:
* `block_type/block_name/key`       (for named blocks)
* `block_type/key`                  (for unnamed blocks)

Values are encoded in these formats:
* __Number__ - `0`
* __String__ - `"it's some text"`
* __List__ - `[ 1, 2, "text" ]`
* __Map__ - `{ "key": "value", "other": "another" }`
* __Boolean__ - `on` or `off`
* __Null__ - `undef`

**`CONFGET`** fetches and displays the current configuration value at a
specified location. Requires the `confget` oper flag.
```
CONFGET <server_mask> <location>
```
* __server_mask__ - an absolute server name or server name mask with wildcards.
  all matching servers will respond to the request.
* __location__ - the location of the desired configuration value. see above.

**`CONFSET`** overwrites the current configuration value at the specified
location. Requires the `confset` oper flag.
```
CONFSET <server_mask> <location> <value>
```
* __server_mask__ - an absolute server name or server name mask with wildcards.
  all matching servers will respond to the request.
* __location__ - the location of the desired configuration value. see above.
* __value__ - the desired value in Evented::Configuration format. see above.

The responses to both of these commands will display the value at the given
location. For remote servers, the server name will appear after the value, so
that you know which server the reply belongs to.

**`CONFDEL`** removes the value at the specified location, like `CONFSET` with
`undef`. Requires the `confset` oper flag.
```
CONFDEL <server_mask> <location>
```

### Saving changes to the configuration file

Changes are stored in juno's database, which overrides the configuration
files. To also save them to `etc/ircd.conf`, turn on `write_file`:

```
[ confset ]

    write_file = on
```

This is only read from the configuration files, so it can't be turned on
from IRC. When it's on, each `CONFSET` and `CONFDEL` on that server rewrites
`ircd.conf`, including ones sent from opers on other servers, and the reply
says `(saved to ircd.conf)`:

* An existing key is updated in place, keeping its comment and alignment.
  A key that's commented out in its block (like `#Eval` in `[ api ]`) is
  uncommented. Otherwise the key is added at the end of its block, lined up
  with the keys before it, or a new block is added at the end of the file.
* `CONFDEL` removes the key's lines.
* The rest of the file is kept as it was, except that trailing whitespace is
  removed and there are never more than two blank lines in a row.
* Values are written as plain literals. Strings with anything but ordinary
  characters are double-quoted with the rest escaped, because values are
  evaluated as Perl. `#` is escaped too (`"\x{23}chat"` for `#chat`): the
  parser cuts each line at its first `#`, even inside quotes.
* `include` blocks are never written, and locations that couldn't be read
  back the same way are refused.
* The new file is parsed before it replaces the old one, and must give the
  same value as the database; otherwise the file is left alone and the oper
  is told why. This happens if the key is set in an included file that comes
  after the block in `ircd.conf`. Included files themselves aren't changed.
* The file is replaced in one step, keeping its permissions. If it's a
  symlink, the file it points to is updated.

If saving fails, the change still takes effect from the database.

## Eval

Provides the **`EVAL`** command, which allows you to evaluate some Perl code.
```
EVAL [<channel>] <code>
```
* __channel__ - _optional_, a channel to where the results should be sent. if
  omitted, the user receives the results as server notices. note that the
  fantasy command can be used within channels.
* __code__ - some Perl code to evaluate.

This module should not be loaded on a production server. It shouldn't even
be loaded on a test server if you don't know what you're doing.

The `EVAL` command does not require an oper flag. Instead, the name of the
accepted opers must appear in `etc/evalers.conf`, one per line.

It is also possible to evaluate multiple lines of code using `BLOCK..END`:
```
10:33:18 PM <~mitch> !eval BLOCK
10:33:48 PM <~mitch> !eval if (3 > 2) {
10:33:53 PM <~mitch> !eval    "yes"
10:33:55 PM <~mitch> !eval }
10:33:56 PM <~mitch> !eval END
10:33:57 PM Result: yes
```

**Convenience functions**
* `nick()`: returns the user associated with the provided nickname.
* `serv()`: returns all servers whose names match the provided mask.
* `chan()`: returns the channel associated with the provided channel name.
* `Dump()`: returns the Data::Dumper output for the provided arg
  (Maxdepth = 1).

## Git

Provides two commands for managing the IRCd git repository:
`UPDATE` and `CHECKOUT`.

**`UPDATE`** runs `git pull` and `git submodule update`. This updates the local
repository from the remote. Requires the `update` oper flag.
```
UPDATE [<server_mask>]
```
* __server_mask__ - _optional_, an absolute server name or server name mask with
  wildcards. all matching servers will respond to the request. defaults to
  the local server.

**`CHECKOUT`** runs `git checkout` in order to switch between branches and such.
This is particularly useful when upgrading from one stable release to the next.
Requires the `checkout` oper flag.
```
CHECKOUT [<server_mask>] <branch/tag/commit>
```
* __server_mask__ - _optional_, an absolute server name or server name mask with
  wildcards. all matching servers will respond to the request. defaults to
  the local server.
* __branch/tag/commit__ - what you wish to check out; e.g. `juno12-mihret`.

## Grant

Allows the dynamic addition and removal of oper permissions directly from IRC.

**`GRANT`** applies privileges to a user, making them an IRC operator if they
weren't one already. Note that, if the target user is remote, the remote server
may choose to silently reject the grant request, depending on the uplink
privileges. Flags can't be changed for users on TS6 servers. Requires the
`grant` oper flag.
```
GRANT <nick> <flag> [<flag> ...]
```
* __nick__ - the nickname of the target user.
* __flag__ - an oper flag to be granted. any number of flags can be provided in
  a space-separated list. flags can't start with `-`.

**`UNGRANT`** does the opposite. A user left with no flags is no longer an IRC
operator, and loses their server notices until they `OPER` again. Requires the
`grant` oper flag.
```
UNGRANT <nick> <flag> [<flag> ...]
```
* __nick__ the nickname of the target user.
* __flag__ - an oper flag to be revoked, or `*` for all of them. any number of
  flags can be provided in a space-separated list.

Note that by giving an oper the `grant` flag, you are essentially giving him
complete and total control over the IRC server, as he could easily grant
himself all oper flags.

## Health

**Health** answers monitoring tools over HTTP, so they can tell whether the
server is up and its links are connected without connecting as an IRC client.
It's off unless the module is loaded and the
[`[ health ]`](config.md#health-endpoint) block has a port. It listens on
127.0.0.1 unless told otherwise, and there's no password, so keep it on an
address only your monitoring can reach.

* __`GET /health`__ - a JSON summary. The status is `200` when every link with
  `autoconnect` is connected and `503` when one isn't; the body says which.
* __`GET /metrics`__ - the same numbers in the
  [Prometheus text format](https://prometheus.io/docs/instrumenting/exposition_formats/).

It reports:

* __status__ - `ok`, or `degraded` when a link with `autoconnect` is down.
* __uptime__, __since_reload__ - seconds since the server started, and since
  its code was last reloaded with `RELOAD` (or started, if it hasn't been).
* __users__ - users on this server (`local`) and on the network (`global`),
  counted as `LUSERS` counts them.
* __connections__ - connections to this server, registered or not.
* __channels__, __servers__ - channels and servers on the network, and how many
  servers are linked to this one directly.
* __links__ - every server with a `[ connect ]` block: whether it's connected,
  whether it autoconnects, and the bytes waiting to be sent to it.
* __messages__ - lines read from clients and servers since the module was
  loaded, and per second over the last minute.
* __sendq__ - bytes waiting to be sent, over all connections and the most for
  any one.
* __memory__ - the resident memory of the process in bytes, from
  `/proc/self/statm` or `ps`. `null` if neither can say.

Nothing it reports identifies a user: no nicknames, hosts or channel names.

## Modules

**Modules** allows the dynamic loading and unloading of server modules
directly from IRC.

**`MODLOAD`** attempts to load a module. Requires the `modules` oper flag.
```
MODLOAD <mod_name>
```
* __mod_name__ - the name of the module to be loaded.

**`MODUNLOAD`** attempts to unload a module. Requires the `modules` oper flag.
```
MODUNLOAD <mod_name>
```
* __mod_name__ - the name of the module to be unloaded.

**`MODRELOAD`** attempts to reload a module. Requires the `modules` oper flag.
```
MODRELOAD <mod_name>
```
* __mod_name__ - the name of the module to be reloaded.

**`MODULES`** lists information about the loaded server modules. Requires the
`modules` oper flag.
```
MODULES [mask]
```
* __mask__ - _optional_, only list modules whose names match this mask.

Example response
```
10:53:54 PM   SASL 7.1
10:53:54 PM       Provides SASL authentication
10:53:54 PM       REGISTRATION COMMANDS
10:53:54 PM           AUTHENTICATE
10:53:54 PM       CAPABILITIES
10:53:54 PM           sasl
10:53:54 PM       USER NUMERICS
10:53:54 PM           ERR_SASLABORTED, ERR_SASLALREADY, ERR_SASLFAIL
10:53:54 PM           ERR_SASLTOOLONG, RPL_SASLMECHS, RPL_SASLSUCCESS
```

## Monitor

**Monitor** provides a mechanism by which users can subscribe to client
availability notifications. Its intention is to replace the legacy `ISON` query.
This implementation complies with the
[IRCv3 monitor specification](https://ircv3.net/specs/extensions/monitor).
The size of the monitor list is limited by the `max_monitor` option of the
user's connection class, which is advertised as `MONITOR` in `RPL_ISUPPORT`.

It also provides the
[IRCv3 extended-monitor](https://ircv3.net/specs/extensions/extended-monitor)
capability. Clients with `extended-monitor` receive `AWAY`, `ACCOUNT`,
`CHGHOST` and `SETNAME` for the nicknames they monitor, even without a channel
in common, as long as they also have `away-notify`, `account-notify`, `chghost`
or `setname` respectively. A client that also shares a channel with the user
is only told once.

The module adds one command, MONITOR, which itself has a number of subcommands.

**`MONITOR +`** adds one or more nicknames to the monitor list.
```
MONITOR + <nick>[,<nick2> ...]
```
* __nick__ - the nickname to watch for. multiple nicknames can be provided at
  once, separated by commas.

**`MONITOR -`** removes one or more nicknames from your monitor list.
```
MONITOR - <nick>[,<nick2> ...]
```
* __nick__ - the nickname to stop watching for. multiple nicknames can be
  provided at once, separated by commas.

**`MONITOR L`** displays the current monitor list.
```
MONITOR L
```

**`MONITOR C`** clears the current monitor list.
```
MONITOR C
```

**`MONITOR S`** resynchronizes the current monitor list with the client.
```
MONITOR S
```

## Reload

**Reload** allows you to reload the entire IRCd code without restarting the
server or dropping any connections. It is often used in conjunction with
`UPDATE` and/or `CHECKOUT` provided by the [Git](#git) module.

There is always *some* risk when using **`RELOAD`**. However, it is usually
successful, especially when you have checked out a stable release. The command
is useful both for test servers on devel branches and on production servers that
have checked out stable releases. Requires the `reload` oper flag.
```
RELOAD [<verbosity>] [<server_mask>]
```

* __verbosity__ - _optional_, verbosity flag.
  'v' for verbose or 'd' for debug. note that debug output is extremely lengthy.
* __server_mask__ - _optional_, an absolute server name or server name mask with
  wildcards. all matching servers will respond to the request. defaults to
  the local server.

It is also possible to check out a past version and perform a downgrade. This
may be useful as a temporary solution to revert back to a version before a
significant bug was introduced.

# Extras

This category includes non-essential modules that may not appeal to all users.

## Setname

**Setname** provides the IRCv3 SETNAME extension, allowing users to change their
real name (GECOS) after connecting.

**`SETNAME`** allows a user to change their real name.
```
SETNAME :<new real name>
```
* __new real name__ - the new real name to set.

SETNAME works whether or not the client has negotiated the `setname` capability.
A client with the capability gets the SETNAME back as confirmation, or
`FAIL SETNAME INVALID_REALNAME` if the name is empty or longer than the
`realname` limit in the [`[ limit ]`](config.md#maximum-values) block (advertised as
`NAMELEN` in `RPL_ISUPPORT`). Users with the capability who share a channel with
the user are told about the change.

This extension follows the [IRCv3 setname specification](https://ircv3.net/specs/extensions/setname).

## ReadMarker

**ReadMarker** provides the work-in-progress
[IRCv3 read-marker extension](https://ircv3.net/specs/extensions/read-marker)
as the `draft/read-marker` capability. A read marker is the time of the last
message a user has read in a channel or private conversation, so a user's
clients agree on what has been read. Markers only ever move forward.

**`MARKREAD`** gets or sets the read marker for a channel or nick.
```
MARKREAD <target> [timestamp=YYYY-MM-DDThh:mm:ss.sssZ]
```
* __target__ - a channel or nickname. It doesn't have to exist.
* __timestamp__ - _optional_, the `time` tag of the last message read. Without
  it, the server replies with the marker it has, or `*` if there is none.

A timestamp older than (or the same as) the stored one is ignored, and the
server replies with the stored one. A timestamp in the future is taken as now.
Errors are `FAIL MARKREAD NEED_MORE_PARAMS`, `INVALID_PARAMS` (a target that
isn't a channel or nick, or a timestamp that isn't one) and `INTERNAL_ERROR`.
Clients with the capability get them as `FAIL` even without
`standard-replies`.

A client with the capability also gets `MARKREAD` for a channel after it joins
it, before `RPL_ENDOFNAMES`, and whenever another of the user's clients moves a
marker.

Where markers are kept:

* **Logged in:** per account, shared by every client logged in to it on any
  server. The server with the [Account](#account) module keeps them in its
  database, so they last across restarts. Other servers keep the ones they hear
  about in memory, and the Account server sends a server an account's markers
  just before a client there logs in to it with SASL. Changes reach every
  server over JELP, so load ReadMarker on every server; a server without it
  warns about the `MARKREAD` it doesn't know. Without the Account module
  anywhere (with Atheme over TS6, say), markers live only in memory, on each
  server that has heard about them. They are not sent over TS6.
* **Not logged in:** per connection, in memory, until it closes.

Deleting an account deletes its markers.

## Redact

**Redact** provides the IRCv3 message redaction extension, which lets users
delete messages they've sent, and chanops delete messages in their channels.
It is a draft, so the capability is `draft/message-redaction`.

**`REDACT`** deletes a `PRIVMSG`, `NOTICE` or `TAGMSG`.
```
REDACT <target> <msgid> [:<reason>]
```
* __target__ - the channel or nickname the message was sent to.
* __msgid__ - the `msgid` tag of the message.
* __reason__ - _optional_, why it was deleted.

Only clients with the capability can use `REDACT`; others get
`ERR_UNKNOWNCOMMAND`. It is relayed, like the message was, to the channel's
members or the user it was sent to, and back to the sender, but only to those
with the capability. Clients without it see no change.

juno keeps no message history, so each server remembers the `msgid`, sender,
target and time of the messages that pass through it for a while, and only
those can be redacted:

* Users can redact their own messages within `window` seconds of sending them.
  After that, they get `FAIL REDACT REDACT_WINDOW_EXPIRED`.
* Chanops (halfop and up, like for `KICK`) can redact any message in their
  channel that is still remembered.
* Anything else is `FAIL REDACT REDACT_FORBIDDEN`. If the user couldn't have
  seen the message (not in the channel, or not the private message's sender
  or recipient), or it's too old or not sent to that target, it is
  `FAIL REDACT UNKNOWN_MSGID` instead, so its existence isn't given away.
* A target that doesn't exist is `FAIL REDACT INVALID_TARGET`.

```
[ redact ]

    window = 300    # seconds users can redact their own messages; off = no limit
    keep   = 3600   # seconds msgids are remembered for REDACT
```

The user's own server checks the redaction, then sends it to every server over
JELP. TS6 can't carry it, so users on TS6 servers never see it, and servers
without this module ignore it.

This extension follows the
[IRCv3 message-redaction specification](https://ircv3.net/specs/extensions/message-redaction).

## DNSBL

**DNSBL** provides built-in blacklist checking. It supports both IPv4 and IPv6.

You can have any number of blacklists in your configuration. They are configured
in the following format:
```
[ dnsbl: EFnetRBL ]

    host     = "rbl.efnetrbl.org"
    ipv4     = on
    ipv6     = off
    timeout  = 3
    duration = '1d'
    reason   = "Your host is listed on EFnet RBL. See http://efnetrbl.org/?i=%ip"
```

* __host__ - the hostname of the blacklist. the reversed incoming connection
  address will be prepended to it before performing a DNS query.
* __ipv4__ - _optional_, true if the blacklist supports IPv4.
* __ipv6__ - _optional_, true if the blacklist supports IPv6.
* __timeout__ - _optional_, number of seconds before giving up each query related
  to this blacklist. higher numbers are more effective but may slow the
  registration proccess, especially if the blacklist is at a high load. defaults
  to three seconds.
* __duration__ - _optional_, how long to remember offending IP addresses. if not
  provided, DNSBL caching is disabled.
* __reason__ - _optional_, a human-readable reason for terminating offending
  connections. all instances of `%ip` are replaced with the IP address.

## LOLCAT

**LOLCAT** ALLOWS YOO T SPEKK LIKES AN LOLCATZ.

TEH **`LOLCAT`** COMMAN CAN BE USED TO SEN TRANSLAYTED MESSUJ 2 CHANNEL.
```
LOLCAT <CHANNEL> <MESSUJ>
```

TEH TRANSLAYTED MESSUJ WILL ALSO BE ECHOD BACK 2 TEH SOURCE USR.

## Utf8Only

**Utf8Only** enforces UTF-8 encoding on the network by validating all incoming
messages from clients. Enabling it is preferred for modern IRC clients.

When this module is loaded, every message from a client must be valid UTF-8.
A message which is not is rejected with
`FAIL <command> INVALID_UTF8 :<description>`, or a server notice for clients
without the `standard-replies` capability.

Servers without the module, such as TS6 servers, can still send invalid UTF-8.
It is relayed to other servers unchanged, so that channel names and the like
stay the same across the network, but it never reaches clients: invalid
sequences are replaced with U+FFFD, and message tags with invalid values are
dropped.

The module adds `UTF8ONLY` to the server's `RPL_ISUPPORT` tokens to indicate that
UTF-8 encoding is enforced on the network. See the
[IRCv3 UTF8ONLY specification](https://ircv3.net/specs/extensions/utf8-only).

This helps maintain consistent character encoding across the network and prevents
encoding-related display issues.

## WebSocket

**WebSocket** lets web clients, such as ones running in a browser, connect
over [IRCv3 WebSocket](https://ircv3.net/specs/extensions/websocket). It's what
opens the `wsport` and `wssslport` listen ports; without it they're skipped
with a warning. The list of web pages allowed to connect and the trusted
proxies are set in the configuration: see [WebSocket](config.md#websocket) and
[Proxies](config.md#proxies).

Loading it after startup (`MODLOAD WebSocket`) opens the ports on the next
rehash. Unloading it closes its clients' connections, since nothing else can
read their frames, and its ports refuse new connections until it's loaded again
or the server restarts. Reloading it, or the whole server, keeps them
connected.
