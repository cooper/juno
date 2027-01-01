# juno

Yes.  
It really is an IRC daemon.  
It's written in Perl.  

...  

You can breathe again.  
There. Very good.  

# Introduction

This is juno, a seriously modern IRC daemon written from scratch
in Perl. Really.

> Perl is the right language for IRC. IRC is chock full of various strings and
> other what not, all of which is easily parsed by Perl, where the C IRC daemons
> jump through all kinds of hoops and have really nasty looking code (have you
> ever looked at the Undernet IRC daemon?) Whereas this is, in my opinion, very
> clean.

This software will hopefully surprise you with its novel features and
functionality. It's super easy to install and even comes with a working
configuration, so go ahead and [try it already](#installation).

Come chat with us at
[`#k` on `irc.notroll.net`](irc://irc.notroll.net/k) too.

## YES, this project is maintained!

As of Q4 2025, this project is being developed during my free time. I'm currently
building out additional IRCv3 capabilities and working on InspIRCd linking. Since
PyLink is no longer maintained, and juno has strong foundations for modules and
hot reloading, I intend to expand its bridging capabilities. I am all ears for
other feature requests.

## Features

Here are some things that make juno stand out. You can

* [Check out](doc/modules.md#git) the latest code and [hot reload](doc/modules.md#reload)
  your entire network with one IRC command, without restarting servers or dropping a
  single connection.
* [Link](doc/ts6.md#supported-software) a complex network of various IRCds and
  services packages spanning multiple server protocols.
* [Configure](doc/modules.md#configurationset) servers en masse directly from IRC.
* [Write](doc/index.md#technical) modules for the easy-to-use event-based
  module API.

Plus, juno

* Is free and open-source with [over 15 years of development](doc/history.md).
* Is written in Perl, making it fun and easy to tinker with and extend.
* Is already way more feature-complete than you're likely expecting.
* Is extensively [documented](doc/index.md).
* Is excessively [configurable](doc/config.md), but also runs out-of-the-box.
* Consists entirely of [modules](doc/modules.md) that can be optionally loaded.
* Supports the latest [IRCv3](doc/ircv3.md) standards.
* Supports multiple server protocols, including [TS6](doc/ts6.md#supported-software)
  and [JELP](doc/technical/proto/jelp.md).
* Fully supports most IRC Services (Atheme, Anope, PyLink, etc.).

See [Concepts](doc/concepts.md) for more on my goals for juno.

# Setup and operation

## Installation

Before installing juno, install the **tools** for a common building environment
(a compiler, `make`, etc.) Below is an example on a Debian-based distribution.
Also install a few **Perl modules** from the CPAN:

```bash
sudo apt-get install build-essential libssl-dev zlib1g-dev
cpanm --sudo IO::Async IO::Async::SSL IO::Socket::IP Socket::GetAddrInfo JSON JSON::XS DBD::SQLite
```

Alternatively, once you've cloned the repository (below), you can install the
modules listed in the `cpanfile` into `local/` within it. `./juno` uses them
automatically:

```bash
cpanm -L local --installdeps .
```

The Account module hashes local passwords with Argon2id if `Crypt::Argon2` is
installed (`cpanm -L local Crypt::Argon2`), and with PBKDF2 otherwise.

Once you've installed the appropriate Perl packages, **clone the repository**:

```bash
git clone --recursive https://github.com/cooper/juno.git
# OR (whichever is available on your git)
git clone --recurse-submodules https://github.com/cooper/juno.git
```

If your `git` does not support recursive cloning, or if you forgot to specify,
run `git submodule update --init` to check out the submodules.

Next, **pick a release**. The default branch is `master` which is the
development branch and might be broken at any given moment.
```bash
git checkout juno13-ava
```

Now [**set up SSL**](#ssl-setup) if you want or skip to the
[**configuration**](#configuration).

### SSL setup

Run `./juno genssl` to generate your self-signed SSL certificate.

In the configuration, use the `sslport` key in your `listen` block(s) to specify
the port(s) on which to listen for secure connections. If you're setting up
`connect` blocks with the `ssl` option enabled, you will also need to listen
on more port(s) using the format: `<protocol name>sslport`; e.g. `ts6sslport`.

For web clients, `wssslport` listens for WebSocket connections over TLS
(`wss://`) with the same certificate, when the `WebSocket` module is loaded. See [WebSocket](doc/config.md#websocket)
for that and the list of web pages allowed to connect, and
[Proxies](doc/config.md#proxies) if it's behind Cloudflare Tunnel, nginx or
another proxy.

## Configuration

juno comes with a working example configuration. So if you want to try it with
next to no effort, just copy `etc/ircd.conf.example` to `etc/ircd.conf`.
The password for the default oper account `admin` is `k`. You'll want to change that.

The config is for the most part self-explanatory, but the [configuration spec](doc/config.md)
has all the details.

The configuration holds passwords and secrets (`send_password`,
`oauth_client_secret`, oper passwords), so make it readable only by the user
juno runs as:

```
chmod 600 etc/ircd.conf
```

Do the same for any file it includes. juno logs a warning at start-up and on
rehash if `ircd.conf` or an included file can be read by its group or by
everyone. For oper passwords, use `./juno mkpasswd` and pick the salted hash
(`argon2id`, or `pbkdf2` without Crypt::Argon2).

Note that, because juno ships with a configuration suitable for fiddling, the
default values in the `limit` block are rather low. A production IRC server may
require higher limits on connection and client count, for example.

## Operation

Most actions for managing the IRC server are committed with the `juno` script.

```
usage: ./juno [action]
    start       start juno IRCd
    forcestart  attempt to start juno under any circumstances
    stop        terminate juno IRCd
    debug       start in NOFORK mode with printed output
    forever     run continuously
    foreverd    run continuously in debug mode
    rehash      rehash the server configuration file
    reload      reload the server's code, like the RELOAD command
    mkpasswd    runs the password generator
    backup FILE copy the database to FILE, even while running
    dev         various developer actions (./juno dev help)
    help        print this information
```

* __start__: Runs the server in the background as a daemon.

* __forcestart__: Runs the server in the background, ignoring the PID file if it
  appears to already be running.

* __stop__: Terminates the IRCd if it is currently running.

* __debug__: Runs the IRCd in the foreground, printing the logging output. Note,
 the log messages do NOT include raw messages as many IRC softwares do in debug mode.

* __forever__: Runs the IRCd continuously in the background. In other words, if
  it is stopped for any reason (such as a crash or exploit or SHUTDOWN), it will
  start again (with an incremental timeout if stopping repeatedly).

* __foreverd__: Runs the IRCd continuously in the foreground, printing the
  logging output.

* __rehash__: Notifies the currently-running server to reload its configuration
  file.

* __reload__: Notifies the currently-running server to reload its code, the
  way `/RELOAD` does, without anyone being disconnected. Run it after updating
  the code (see [Upgrading](#upgrading)).

* __mkpasswd__: Runs the script for generating encrypted passwords for use in
  oper and connect blocks in the server configuration. It reads the password
  without echoing it. Its default is a salted, slow hash (`argon2id` or
  `pbkdf2`), which oper blocks accept; connect blocks still take only the
  unsalted ones.

* __backup__: Writes a consistent copy of the database to a file, without
  stopping the server. See [Backing up and restoring](#backing-up-and-restoring).

* __dev__: Includes a number of subcommand tools for developers; see
  `./juno dev help`.

On Windows, start juno with `juno-start.bat`.

## Upgrading

To upgrade an existing repository, run the following commands:

```bash
git pull origin master
git submodule update --init
git checkout <desired release tag>
./juno reload
```

**OR** (from IRC with the Git module loaded)

1. `/UPDATE`
2. `/CHECKOUT <desired release tag>`
3. `/RELOAD`

## Backing up and restoring

Everything juno keeps across restarts is in one SQLite database,
`db/conf.db`: accounts (passwords, certificate fingerprints and deleted names),
permanent channels, bans, and changes made with `CONFSET`. Copying that file
with `cp` while the server is running can catch it in the middle of a write, so
back it up with:

```
./juno backup /somewhere/safe/juno-2026-12-20.db
```

It copies the database in a single read transaction, so the copy is the
database as it was at one moment (the server's writes wait the moment it
takes). It checks the copy (SQLite's integrity check, and the same number of
rows in every table) before giving it the name you asked for, and it won't
overwrite a file that's already there. Only you can read the copy, since it has
password hashes and email addresses in it. `bin/backup RUN_DIR FILE` is the same
thing for a server in another directory, which is handy from cron.

To restore a copy:

1. Stop the server: `./juno stop`.
2. Move the old database aside, along with anything beside it:
   `mkdir db/old && mv db/conf.db* db/old/`. A leftover `conf.db-journal`
   would be played back onto the restored copy and damage it.
3. Put the copy in its place: `cp /somewhere/safe/juno-2026-12-20.db db/conf.db`.
4. Start the server: `./juno start`.

The same steps restore it onto a different server of the same network, for
example to move a server to a new machine, with two things to check first:

* The data is only used by the modules that keep it, so the new server needs
  them in its `[ api ]` block too: `Account` for accounts,
  `Channel::Permanent` for permanent channels and the `Ban` modules for bans.
* `CONFSET` changes are stored in the database and take precedence over the
  configuration files, so the copy brings the old server's along. Look at them
  with `sqlite3 db/conf.db 'SELECT * FROM configuration'` before starting the
  server, and remove any that don't belong on the new one (or all of them, with
  `DELETE FROM configuration`).

The database isn't all a server needs. Keep these too:

* The configuration: `etc/ircd.conf`, everything it includes (like
  `etc/class.conf`), and the MOTD file.
* The TLS certificate and key, `etc/ssl/cert.pem` and `etc/ssl/key.pem`
  unless the `[ ssl ]` block says otherwise. The key is a secret, so keep its
  copy somewhere as private as the server itself.

# Information

## Contact

Go to [`#k` on `irc.notroll.net`](irc://irc.notroll.net/k).

[File issues and feature requests here.](https://github.com/cooper/juno/issues)

## Author

Mitchell Cooper, aka cooper on irc.notroll.net #k

I've been working on this forever; see [history](doc/history.md)

## License

This is free software released under the [ISC license](LICENSE).
