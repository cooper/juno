# Copyright (c) 2026, Mitchell Cooper
#
# Account.pm
#
# @name:            'Account'
# @package:         'M::Account'
# @description:     'built-in account services backed by an identity provider'
#
# @depends.bases+   'AddUser', 'UserCommands', 'UserNumerics', 'RegistrationCommands', 'Capabilities', 'OperNotices'
# @depends.modules+ 'SASL'
#
# @author.name:     'Mitchell Cooper'
# @author.website:  'https://github.com/cooper'
#
# This module makes juno its own SASL agent. Accounts can live in an identity
# provider, so people use the same account and credentials everywhere, or
# have a local password stored here (as a slow hash), or both:
#
#   PLAIN         the local password, then an LDAP simple bind as the account
#   OAUTHBEARER   OAuth 2.0 token introspection (RFC 7628, RFC 7662)
#   EXTERNAL      TLS client certificate fingerprints, added with CERTFP
#
# Accounts can be registered from IRC with draft/account-registration
# (REGISTER) or NickServ REGISTER. An optional hook (register_url) creates
# them in an outside directory too.
#
# Opers with the fregister flag can register an account for someone
# (FREGISTER, or NickServ FREGISTER), who sets its password with a one-time
# setup code (NickServ SETPASS).
#
# Opers with the accounts flag can list, show and delete accounts (ACCOUNTS,
# or NickServ LIST, INFO and DROP), and owners can delete their own (NickServ
# DROP with the password).
#
# Account is meant to be loaded on every juno server. Each one keeps its own
# copy of the accounts, and Account::JELP keeps the copies in sync, the way
# Ban::JELP does for bans. Every server then serves its own clients, and
# accounts keep working on both sides of a netsplit. Account data only goes
# over links that use TLS, unless the connect block has
# unsafe_plaintext_accounts.
#
# The agent is a virtual user (SaslServ by default) with umode +S, and so is
# NickServ. Every server running Account has its own, and they exist only on
# that server as far as other juno servers are concerned (fake_local). TS6
# servers do see them, and reach them with ENCAP SASL, so a charybdis or
# solanum server linked to juno can use them just like it would use Atheme.
#
package M::Account;

use warnings;
use strict;
use 5.010;

use MIME::Base64;
use IO::Async::Function;
use Digest::SHA qw(hmac_sha256_hex sha256_hex);
use Scalar::Util qw(weaken);
use POSIX qw(strftime);
use utils qw(conf broadcast notice gnotice ref_to_list irc_match);

our ($api, $mod, $pool, $conf, $me);

our (
    $agent,         # the SaslServ virtual user
    $nickserv,      # the NickServ virtual user, if the nick was free
    $worker,        # IO::Async::Function which talks to the identity provider
    $table,         # Evented::Database certfp table
    $passwords,     # Evented::Database local password table
    $deleted,       # Evented::Database table of deleted account names
    $markers,       # Evented::Database table of read markers (ReadMarker)
    %mechanisms,    # mechanism name => { start, data }
    %sessions,      # client UID => session hash
    %registering,   # account name => true while a registration is underway
    %registered_by  # IP => [ times of recent registrations ]
);

our %user_numerics = (
    RPL_CERTFPLIST    => [ 760, '%s %s :%s'                             ],
    RPL_ENDOFCERTFPS  => [ 761, '%s :End of certificate fingerprints'   ]
);

our %user_commands = (
    CERTFP => {
        code    => \&ucmd_certfp,
        desc    => 'manage TLS certificates which log in to your account',
        params  => '*(opt) *(opt)'
    },
    ACCOUNTS => {
        code    => \&ucmd_accounts,
        desc    => 'list, show and delete accounts',
        params  => '-oper(accounts) *(opt) *(opt)'
    },
    FREGISTER => {
        code    => \&ucmd_fregister,
        desc    => 'register an account for someone',
        params  => '-oper(fregister) * *(opt)'
    }
);

# Evented::Database certfp table format
my @certfp_format = (
    certfp  => 'TEXT COLLATE NOCASE',   # fingerprint, as in $conn->{certfp}
    account => 'TEXT COLLATE NOCASE',   # account name
    added   => 'INTEGER'                # UNIX time added
);

# Evented::Database password table format. an account an oper registered
# (FREGISTER) has a row with no hash until its owner sets a password.
my @password_format = (
    account => 'TEXT COLLATE NOCASE',   # account name
    hash    => 'TEXT',                  # PHC string: $argon2id$... or $pbkdf2-sha256$...
    email   => 'TEXT',                  # email given at registration, if any
    added   => 'INTEGER',               # UNIX time registered
    changed => 'INTEGER',               # UNIX time the password last changed
    ip      => 'TEXT',                  # IP registered from
    modified => 'INTEGER',              # UNIX time anything about it changed
    origin  => 'TEXT',                  # server it was registered on
    by      => 'TEXT',                  # the oper who registered it, for FREGISTER
    setup   => 'TEXT',                  # SHA-256 of its unused setup code
    setup_expires => 'INTEGER'          # UNIX time the setup code stops working
);
# a row without a hash is an account that only has certificates, or one from
# the directory that's known here. either way, it's a record that is synced.

# Evented::Database deleted account table format. a name stays here until
# it's registered again or someone logs in to it through the directory.
my @deleted_format = (
    account => 'TEXT COLLATE NOCASE',   # account name
    deleted => 'INTEGER',               # UNIX time deleted
    by      => 'TEXT'                   # who deleted it
);

# Evented::Database read marker table format (draft/read-marker). the
# ReadMarker module keeps them here when this server has the accounts.
my @marker_format = (
    account => 'TEXT COLLATE NOCASE',   # account name
    target  => 'TEXT',                  # channel or nick, irc_lc'd
    time    => 'TEXT'                   # YYYY-MM-DDThh:mm:ss.sssZ
);

# FAIL REGISTER codes a registration hook may answer with
my %hook_codes = map { $_ => 1 } qw(
    ACCOUNT_EXISTS BAD_ACCOUNT_NAME WEAK_PASSWORD UNACCEPTABLE_PASSWORD
    INVALID_EMAIL UNACCEPTABLE_EMAIL TEMPORARILY_UNAVAILABLE
);

sub init {

    # certificate fingerprints for EXTERNAL.
    $table = $conf->table('account_certfps')                or return;
    $table->create_or_alter(@certfp_format);

    # local password hashes for PLAIN.
    $passwords = $conf->table('account_passwords')          or return;
    $passwords->create_or_alter(@password_format);

    # deleted account names.
    $deleted = $conf->table('account_deleted')              or return;
    $deleted->create_or_alter(@deleted_format);

    # read markers, for ReadMarker.
    $markers = $conf->table('account_read_markers')         or return;
    $markers->create_or_alter(@marker_format);

    # what opers do with accounts goes to opers and the log.
    $mod->register_oper_notice(
        name   => shift @$_,
        format => shift @$_
    ) or return foreach (
        [ account_list        => '%s listed accounts matching %s'           ],
        [ account_show        => '%s looked up account %s'                  ],
        [ account_delete      => '%s deleted account %s (%d logged out)'    ],
        [ account_delete_fail => '%s gave the wrong password to delete account %s' ],
        [ account_directory   => 'Account %s: %s'                           ],
        [ account_fregister   => '%s registered account %s (%s)'            ],
        [ account_setup       => 'Account %s was set up with its setup code by %s' ],
        [ account_no_sync     => 'Not sharing accounts with %s: the link does not use TLS' ],
        [ account_conflict    => 'Account %s was registered on %s and on %s during a split; the one from %s wins' ]
    );

    # accounts are kept in sync with other servers over JELP.
    $mod->add_companion_submodule('JELP::Base', 'JELP');

    # the worker which talks to the identity provider and hashes passwords.
    # it runs in its own process so a slow LDAP server, token endpoint or
    # registration hook never blocks the ircd.
    $worker = IO::Async::Function->new(
        code         => \&_worker,
        max_workers  => 4,
        idle_timeout => 60
    );
    $::loop->add($worker);

    # mechanisms, by what is configured.
    add_mechanisms();

    # the agent. it must exist before SASL looks for it.
    create_agent()                                          or return;

    # NickServ, for clients without draft/account-registration.
    create_nickserv();

    # registration with draft/account-registration. the commands are always
    # there and say so when registration is off; the capability is offered
    # only while it's on. both follow the configuration across a REHASH.
    $mod->register_capability('draft/account-registration',
        value         => registration_cap_value(),
        manual_enable => 1
    ) or return;
    $mod->register_registration_command(
        name       => 'REGISTER',
        code       => \&rcmd_register,
        after_reg  => 1,
        parameters => 3
    ) or return;
    $mod->register_registration_command(
        name       => 'VERIFY',
        code       => \&rcmd_verify,
        after_reg  => 1,
        parameters => 2
    ) or return;
    update_registration();
    $pool->on(rehash_after => \&update_registration, 'account.registration');

    # sessions die with their connections.
    $pool->on('connection.done' => \&on_conn_done, 'account.sessions');

    # a server that was split when an account was deleted comes back with
    # its users still logged in to it.
    $pool->on('server.end_burst' => \&on_end_burst, 'account.deleted');

    return 1;
}

sub void {
    if ($worker) {
        $worker->stop;
        $::loop->remove($worker) if $worker->loop;
        undef $worker;
    }
    %sessions = ();
    return 1;
}

#####################
### CONFIGURATION ###
################################################################################

# config shortcut
sub aconf { conf('accounts', @_) }

# an on/off option. off reads as undef, the same as unset, so look for the key.
sub aconf_bool {
    my ($key, $default) = @_;
    my %block = $conf->hash_of_block('accounts');
    return exists $block{$key} ? $block{$key} : $default;
}

# true if a mechanism can be offered.
sub add_mechanisms {
    %mechanisms = ();

    # PLAIN checks local passwords, then LDAP if there's an LDAP server.
    $mechanisms{PLAIN} = {
        start => \&plain_start,
        data  => \&plain_data
    };
    if (length aconf('ldap_url') && !eval { require Net::LDAP; 1 }) {
        L('PLAIN only checks local passwords: Net::LDAP is not installed');
    }

    # OAUTHBEARER needs a token introspection endpoint.
    if (length aconf('oauth_introspect_url')) {
        $mechanisms{OAUTHBEARER} = {
            start => \&oauthbearer_start,
            data  => \&oauthbearer_data
        };
    }

    # EXTERNAL is on unless disabled.
    if (aconf_bool(certfp => 1)) {
        $mechanisms{EXTERNAL} = {
            start => \&external_start,
            data  => \&external_data
        };
    }

    return 1;
}

# the comma-separated list of mechanisms we offer.
sub mechanism_list { join ',', sort keys %mechanisms }

#############
### AGENT ###
################################################################################

sub create_agent {
    my $nick = conf('services', 'saslserv') || 'SaslServ';

    # someone else has the nick. this is probably services from before we
    # took over; we can't use it.
    my $existing = $pool->lookup_user_nick($nick);
    if ($existing && !$existing->{account_agent}) {
        L("Can't create SASL agent: $nick is in use by ".$existing->full);
        return;
    }

    $agent = $mod->add_user('saslserv',
        nick  => $nick,
        ident => 'SaslServ',
        cloak => $me->name,
        real  => 'SASL authentication agent',
        modes => [ 'service' ],
        fake_local => 1
    ) or return;
    $agent->{account_agent} = 1;
    $agent->set_mode('service');
    weaken($agent);

    # tell everyone what we offer. this enables the sasl capability.
    my $list = M::SASL::set_mechanisms(mechanism_list());
    broadcast(sasl_mechlist => $me, $list) if $list;
    M::SASL::find_saslserv();

    L("SASL agent is $$agent{nick}; mechanisms: ".(mechanism_list() || 'none'));
    return $agent;
}

# true if this is our agent.
sub is_our_agent {
    my $user = shift or return;
    return $user->{account_agent} && $agent && $user == $agent;
}

# the protocol modules use this to recognize SASL meant for our agent.
sub is_agent_uid {
    my $uid = shift // return;
    return $agent && $agent->id eq $uid;
}

################
### SESSIONS ###
################################################################################

# A session is one SASL exchange. It knows how to answer the client, whether
# the client is on this server (conn) or on another one (server, uid).
#
#   uid         the client's UID
#   conn        the connection, if local
#   ip          its IP address, if local
#   server      the client's server, if remote
#   mech        the mechanism name
#   buf         client data received so far (base64)
#   certfp      the client's TLS certificate fingerprint, if any
#   busy        true while waiting on the identity provider
#
sub new_session {
    my %s = @_;
    my $old = delete $sessions{ $s{uid} };
    return $sessions{ $s{uid} } = { %s, buf => '' };
}

sub end_session {
    my $s = shift;
    delete $sessions{ $s->{uid} } if $sessions{ $s->{uid} } &&
        $sessions{ $s->{uid} } == $s;
    $s->{ended}++;
}

sub on_conn_done {
    my ($conn) = @_;
    my $s = $conn->{uid} ? $sessions{ $conn->{uid} } : undef;
    end_session($s) if $s;
}

# send a challenge (raw bytes). base64 in chunks of 400, with a trailing
# '+' if the last chunk is exactly 400 bytes.
sub challenge {
    my ($s, $bytes) = @_;
    return if $s->{ended};
    my $b64 = length $bytes ? encode_base64($bytes, '') : '';
    my @chunks = $b64 =~ /(.{1,400})/gs;
    push @chunks, '+' if !@chunks || length $chunks[-1] == 400;
    send_data($s, $_) for @chunks;
}

sub send_data {
    my ($s, $data) = @_;
    if ($s->{conn}) {
        $s->{conn}->send("AUTHENTICATE $data");
        return;
    }
    $s->{server}->forward(sasl_client_data =>
        $me,                    # source server
        $s->{server}->name,     # server mask target
        $agent->id,             # our agent
        $s->{uid},              # the client
        $data
    );
}

# authentication succeeded as $act_name.
sub succeed {
    my ($s, $act_name) = @_;
    return if $s->{ended};
    end_session($s);
    D("SASL $$s{mech} login for $$s{uid} as $act_name");

    # a deleted account that's still in the directory. it's in use again.
    # a record newer than the deletion tells the other servers so.
    if (defined(my $when = deleted_at($act_name))) {
        $deleted->rows(account => $act_name)->delete;
        touch_record($act_name, $when);
    }

    # local client
    if (my $conn = $s->{conn}) {
        login_conn($conn, $act_name);
        $conn->numeric('RPL_SASLSUCCESS');
        delete $conn->{sasl_failures};
        delete $conn->{sasl_agent};
        $conn->{sasl_complete} = 1;
        return 1;
    }

    # remote client. its server gets the account's read markers first, so it
    # has them by the time the client joins anything. then it applies the
    # login, then hears we're done.
    M::ReadMarker::send_account_markers($s->{server}, $act_name)
        if defined &M::ReadMarker::send_account_markers;
    my @common = ($me, $s->{server}->name);
    $s->{server}->forward(sasl_conn_info =>
        @common, $s->{uid}, '*', '*', '*', $act_name);
    $s->{server}->forward(sasl_done =>
        @common, $agent->id, $s->{uid}, 'S');
    return 1;
}

# authentication failed.
sub fail {
    my ($s, $why) = @_;
    return if $s->{ended};
    end_session($s);
    D("SASL $$s{mech} failed for $$s{uid}: ".($why // 'no reason'));

    # local client
    if (my $conn = $s->{conn}) {
        $conn->numeric('ERR_SASLFAIL');
        delete $conn->{sasl_agent};
        $conn->{sasl_failures}++;
        M::SASL::check_failures($conn);
        return;
    }

    # remote client
    $s->{server}->forward(sasl_done =>
        $me, $s->{server}->name, $agent->id, $s->{uid}, 'F');
    return;
}

# log a local connection or user in.
sub login_conn {
    my ($conn, $act_name) = @_;
    my $user = $conn->user;

    # registered. it's a login like any other, so it goes to the network.
    if ($user) {
        my $old = $user->{account} ? $user->{account}{name} : '';
        return $user->do_login($act_name) if lc $old ne lc $act_name;
        $user->numeric(RPL_LOGGEDIN => $user->full, $act_name, $act_name);
        return 1;
    }

    # not registered yet. SASL logs the user in once it is, before it is
    # propagated, so the account goes out with the user.
    return M::SASL::update_account($conn, undef, $act_name);
}

##################
### SASL INPUT ###
################################################################################

# AUTHENTICATE from a local connection, after SASL has checked it.
sub local_authenticate {
    my ($conn, $arg) = @_;
    my $s = $sessions{ $conn->{uid} };

    # no session: this is the mechanism.
    if (!$s) {
        my $mech = uc $arg;
        if (!$mechanisms{$mech}) {
            $conn->numeric(RPL_SASLMECHS => mechanism_list());
            $conn->numeric('ERR_SASLFAIL');
            return;
        }
        $conn->{sasl_agent} = $agent->id;
        $s = new_session(
            uid    => $conn->{uid},
            conn   => $conn,
            ip     => $conn->{ip},
            mech   => $mech,
            certfp => $conn->{certfp}
        );
        weaken($s->{conn});
        $mechanisms{$mech}{start}->($s);
        return 1;
    }

    return client_data($s, $arg);
}

# a local connection aborted.
sub local_abort {
    my $conn = shift;
    my $s = $sessions{ $conn->{uid} // '' } or return;
    end_session($s);
    delete $conn->{sasl_agent};
}

# SASL from another server to our agent.
#
#   $source_serv    the client's server
#   $uid            the client's UID
#   $mode           S, C, D or H
#   $data           mechanism (S), data (C), done mode (D), host (H)
#   $extra          certfp (S) or IP (H)
#
sub remote_sasl {
    my ($source_serv, $uid, $mode, $data, $extra) = @_;
    my $s = $sessions{$uid};

    # start
    if ($mode eq 'S') {
        my $mech = uc($data // '');
        if (!$mechanisms{$mech}) {
            $source_serv->forward(sasl_mechanisms =>
                $me, $source_serv->name, $agent->id, $uid, mechanism_list());
            $source_serv->forward(sasl_done =>
                $me, $source_serv->name, $agent->id, $uid, 'F');
            return 1;
        }
        $s = new_session(
            uid    => $uid,
            server => $source_serv,
            mech   => $mech,
            certfp => (length $extra && $extra ne '0') ? $extra : undef
        );
        weaken($s->{server});
        $mechanisms{$mech}{start}->($s);
        return 1;
    }

    # client data
    if ($mode eq 'C') {
        return if !$s;
        return client_data($s, $data);
    }

    # aborted, or done for whatever reason
    if ($mode eq 'D') {
        end_session($s) if $s;
        return 1;
    }

    # host info. we don't use it.
    return 1;
}

# base64 client data. a 400-byte chunk means more is coming.
sub client_data {
    my ($s, $chunk) = @_;

    # we're waiting on the identity provider. the client shouldn't be
    # sending anything now.
    if ($s->{busy}) {
        fail($s, 'data while busy');
        return;
    }

    $s->{buf} .= $chunk unless $chunk eq '+';
    if (length $s->{buf} > 8192) {
        fail($s, 'too much data');
        return;
    }
    return 1 if length $chunk == 400;

    # decode it.
    my $b64 = delete $s->{buf};
    $s->{buf} = '';
    if ($b64 =~ m/[^A-Za-z0-9+\/=]/) {
        fail($s, 'invalid base64');
        return;
    }
    my $bytes = decode_base64($b64);
    $mechanisms{ $s->{mech} }{data}->($s, $bytes);
    return 1;
}

##################
### MECHANISMS ###
################################################################################

# account names: what the identity provider calls them, lowercased.
sub valid_account {
    my $name = shift // return;
    $name = lc $name;
    return if $name !~ m/^[a-z0-9][a-z0-9._-]{0,63}$/;
    return $name;
}

### PLAIN (RFC 4616) ###

sub plain_start { challenge(shift, '') }

sub plain_data {
    my ($s, $bytes) = @_;
    my ($authzid, $authcid, $password) = split /\0/, $bytes, 3;

    # authzid must be empty or the same account.
    my $act_name = valid_account($authcid);
    if (!$act_name || !length $password ||
      (length $authzid && lc $authzid ne $act_name)) {
        fail($s, 'malformed PLAIN');
        return;
    }

    # too many wrong passwords for this account lately. the identity provider
    # isn't asked, so guessing here can't lock the account out there.
    if (my $wait = M::SASL::failure_wait(account => $act_name)) {
        $s->{conn}->server_notice(SASL => 'Too many failed logins for '.
            "$act_name. Try again in $wait seconds") if $s->{conn};
        fail($s, 'too many failures for the account');
        return;
    }

    # the local password, then a bind as the account. a name that doesn't
    # exist counts like a wrong password, so waits don't tell which do.
    my $hash = local_hash($act_name);
    my $ldap = ldap_options();
    if (!defined $hash && !$ldap) {
        M::SASL::add_failure(account => $act_name);
        fail($s, 'no such account');
        return;
    }
    ask($s, check_password => [ $hash, $ldap, $act_name, $password ], sub {
        my ($ok, $why) = @_;
        return $ok ? succeed($s, $act_name) : fail($s, $why);
    }, sub {
        # this counts even if the client left or aborted before the answer
        # came. then it never reaches fail(), which counts it for the address.
        my ($ok, $why, $wrong) = @_;
        M::SASL::clear_failures(account => $act_name) if $ok;
        M::SASL::add_failure(account => $act_name)    if !$ok && $wrong;
        M::SASL::add_failure(ip => M::SASL::ip_key($s->{ip}))
            if !$ok && $s->{ended};
    });
}

# the local password hash for an account, if it has one.
sub local_hash {
    my $act_name = shift;
    my ($hash) = $passwords->rows(account => $act_name)->select('hash');
    return $hash;
}

# LDAP options, or nothing if there's no LDAP server to bind to.
sub ldap_options {
    return if !length aconf('ldap_url') || !eval { require Net::LDAP; 1 };
    return {
        url     => aconf('ldap_url'),
        bind_dn => aconf('ldap_bind_dn') || 'name=%s',
        ca_file => aconf('ldap_ca_file'),
        verify  => aconf_bool(ldap_verify => 1),
        timeout => aconf('timeout') || 10
    };
}

# what's needed to look a name up in the LDAP directory, or nothing if it
# can't be. by default that's the entry at ldap_bind_dn, where logins go.
# ldap_search_base (with ldap_search_filter) overrides it, for directories
# whose bind name isn't the entry's DN.
sub ldap_search_options {
    my $ldap = ldap_options() or return;
    my %search = (
        %$ldap,
        dn       => aconf('ldap_search_dn'),
        password => aconf('ldap_search_password')
    );
    my $base = aconf('ldap_search_base');
    return { %search,
        base   => $base,
        filter => aconf('ldap_search_filter') || '(uid=%s)'
    } if length $base;

    # the bind DN has to be set, and has to be a DN with the name in it.
    my $bind_dn = aconf('ldap_bind_dn');
    return if !length $bind_dn || $bind_dn !~ m/%s/;
    require Net::LDAP::Util;
    return if !Net::LDAP::Util::ldap_explode_dn($bind_dn =~ s/%s/name/gr);
    return { %search, entry => $bind_dn };
}

# true if accounts can also come from somewhere other than this server.
sub has_directory {
    return length aconf('ldap_url') || length aconf('oauth_introspect_url');
}

### EXTERNAL (RFC 4422) ###

sub external_start {
    my $s = shift;
    if (!length $s->{certfp}) {
        fail($s, 'no certificate');
        return;
    }
    challenge($s, '');
}

sub external_data {
    my ($s, $authzid) = @_;
    my @accounts = accounts_for_certfp($s->{certfp});

    # the client asked for a specific account.
    if (length $authzid) {
        my $want = lc $authzid;
        return succeed($s, $want) if grep { $_ eq $want } @accounts;
        return fail($s, 'certificate is not on that account');
    }

    # one account, or the client must say which.
    return succeed($s, $accounts[0]) if @accounts == 1;
    return fail($s, @accounts ? 'ambiguous certificate' : 'unknown certificate');
}

sub accounts_for_certfp {
    my $fp = shift;
    return map lc, $table->rows(certfp => $fp)->select('account');
}

### OAUTHBEARER (RFC 7628) ###

sub oauthbearer_start { challenge(shift, '') }

sub oauthbearer_data {
    my ($s, $bytes) = @_;

    # after an error, the client sends a single ^A and we say we failed.
    if ($s->{oauth_error}) {
        fail($s, $s->{oauth_error});
        return;
    }

    # gs2-header ^A key=value ^A ... ^A ^A
    my ($gs2, @kvs) = split /\x01/, $bytes;
    my ($cb, $authz) = split /,/, $gs2 // '', 3;
    my %kv = map { split /=/, $_, 2 } grep length, @kvs;
    my ($token) = ($kv{auth} // '') =~ m/^Bearer\s+(\S+)$/i;
    $authz =~ s/^a=// if defined $authz;

    if (($cb // '') !~ m/^[ny]$/ || !length $token) {
        fail($s, 'malformed OAUTHBEARER');
        return;
    }

    ask($s, introspect => [ oauth_options(), $token ], sub {
        my ($ok, $claims) = @_;
        my $why = $ok ? check_claims($claims, $authz) : $claims;

        # good token
        return succeed($s, $why->{account}) if ref $why;

        # bad token: an error challenge, then we fail on the client's reply.
        $s->{oauth_error} = $why // 'invalid token';
        challenge($s, '{"status":"invalid_token"}');
    });
}

sub oauth_options {
    return {
        url       => aconf('oauth_introspect_url'),
        client_id => aconf('oauth_client_id'),
        secret    => aconf('oauth_client_secret'),
        ca_file   => aconf('oauth_ca_file'),
        timeout   => aconf('timeout') || 10
    };
}

# returns { account => name } or a reason it's no good.
sub check_claims {
    my ($claims, $authz) = @_;
    return 'inactive token' if !$claims->{active};

    # it must be meant for us, if we say who we accept tokens from.
    my @clients = @{ aconf('oauth_allowed_clients') || [] };
    if (@clients) {
        my @aud = ref $claims->{aud} ? @{ $claims->{aud} } :
            grep defined, $claims->{aud};
        my %from = map { $_ => 1 } grep defined, $claims->{client_id}, @aud;
        return 'token is for another client' if !grep { $from{$_} } @clients;
    }

    # the account name. some providers include a realm, account@domain.
    my $name = $claims->{ aconf('oauth_account_claim') || 'username' };
    $name =~ s/\@.*$// if defined $name && aconf_bool(oauth_strip_realm => 1);
    my $act_name = valid_account($name) or return 'no account in token';

    return 'token is for another account'
        if length $authz && lc $authz ne $act_name;
    return { account => $act_name };
}

##############
### WORKER ###
################################################################################

# ask the worker something. $then is called with its answer, unless the
# session has ended since. $anyway, if given, is called with it either way.
sub ask {
    my ($s, $what, $args, $then, $anyway) = @_;
    $s->{busy}++;
    work($what, $args, sub {
        my ($err, @answer) = @_;
        delete $s->{busy};
        $anyway->(@answer) if $anyway && !$err;
        return if $s->{ended};
        return fail($s, 'identity provider error') if $err;
        $then->(@answer);
    });
}

# ask the worker something outside of a SASL session. $then is called with
# an error (or undef) and the answer.
sub work {
    my ($what, $args, $then) = @_;
    $worker->call(args => [ $what, @$args ])->on_ready(sub {
        my $f = shift;
        if ($f->is_failed) {
            my ($err) = $f->failure;
            L("$what failed: $err");
            return $then->($err || 'error');
        }
        $then->(undef, $f->get);
    })->retain;
}

# this runs in the worker process.
sub _worker {
    my $what = shift;
    return _check_password(@_)  if $what eq 'check_password';
    return _hash_password(@_)   if $what eq 'hash_password';
    return _register(@_)        if $what eq 'register';
    return _unregister_hook(@_) if $what eq 'unregister';
    return _fregister(@_)       if $what eq 'fregister';
    return _ldap_exists(@_)     if $what eq 'exists';
    return _introspect(@_)      if $what eq 'introspect';
    die "unknown request $what\n";
}

# returns (1) or (0, reason, wrong). the local password first, then LDAP.
# wrong is true if the password was checked and is wrong, not if the
# identity provider couldn't be asked.
sub _check_password {
    my ($hash, $ldap, $act_name, $password) = @_;
    return (1) if defined $hash && _verify_password($hash, $password);
    return _ldap_bind($ldap, $act_name, $password) if $ldap;
    return (0, 'wrong password', 1);
}

# password hashing lives in utils, so bin/mkpasswd and OPER can share it.
sub _hash_password   { utils::hash_password(@_)   }
sub _verify_password { utils::verify_password(@_) }

# registration: the hook if there is one, then hash the password.
# returns (1, hash, message) or (0, code, message).
sub _register {
    my ($hook, $info, $password, $search) = @_;

    # a name the directory has can't be registered here. if the directory
    # can't be asked, nobody is registered on a guess.
    if ($search) {
        my ($asked, $found, $why) = _ldap_exists($search, $info->{account});
        return (0, 'TEMPORARILY_UNAVAILABLE', undef, $why) if !$asked;
        return (0, 'ACCOUNT_EXISTS', 'That account already exists') if $found;
    }

    my ($ok, $code, $message, $why) = $hook ? _register_hook($hook, $info) : 1;
    return (0, $code, $message, $why) if !$ok;
    return (1, _hash_password($password), $message);
}

# POST something to the hook, signed. returns (1, ok, answer) for a JSON
# answer, ok being true if it said yes, or (0, reason).
sub _post_hook {
    my ($hook, $info) = @_;
    require HTTP::Tiny;
    require JSON;
    my $body = JSON->new->canonical->encode($info);
    my $http = HTTP::Tiny->new(
        timeout    => $hook->{timeout},
        verify_SSL => 1
    );
    my $res = $http->post($hook->{url}, {
        content => $body,
        headers => {
            'Content-Type'     => 'application/json',
            'Accept'           => 'application/json',
            'X-Juno-Signature' =>
                'sha256='.hmac_sha256_hex($body, $hook->{secret} // '')
        }
    });
    my $answer = eval { JSON::decode_json($res->{content}) };
    if (ref $answer ne 'HASH') {
        my $why = $res->{status} == 599 ?
            ($res->{content} =~ s/\s+$//r) : "$$res{status} $$res{reason}";
        return (0, "hook: $why");
    }
    return (1, $answer->{ok} && $res->{success}, $answer);
}

# POST the registration to the hook. returns (1, undef, message) or
# (0, code, message, reason to log).
sub _register_hook {
    my ($hook, $info) = @_;
    my ($answered, $ok, $answer) = _post_hook($hook,
        { action => 'register', %$info });
    return (0, 'TEMPORARILY_UNAVAILABLE', undef, $ok) if !$answered;
    my $message = $answer->{message};
    return (1, undef, $message) if $ok;
    my $code = $answer->{code} // '';
    $code = 'TEMPORARILY_UNAVAILABLE' if !$hook_codes{$code};
    return (0, $code, $message);
}

# ask the hook to remove a deleted account from the directory. returns
# (1, message) if it did, or (0, why it didn't).
sub _unregister_hook {
    my ($hook, $info) = @_;
    my ($answered, $ok, $answer) = _post_hook($hook,
        { action => 'delete', %$info });
    return (0, $ok) if !$answered;
    return (1, $answer->{message}) if $ok;
    return (0, $answer->{message} // 'the hook said no');
}

# FREGISTER: the directory and the hook are asked about the name as they are
# for REGISTER, but there is no password to hash. returns (1, undef, message)
# or (0, code, message, reason to log).
sub _fregister {
    my ($hook, $info, $search) = @_;
    if ($search) {
        my ($asked, $found, $why) = _ldap_exists($search, $info->{account});
        return (0, 'TEMPORARILY_UNAVAILABLE', undef, $why) if !$asked;
        return (0, 'ACCOUNT_EXISTS', 'That account already exists') if $found;
    }
    my ($ok, $code, $message, $why) = $hook ? _register_hook($hook, $info) : 1;
    return (0, $code, $message, $why) if !$ok;
    return (1, undef, $message);
}

# returns (1) or (0, reason, wrong). wrong is true for invalidCredentials.
sub _ldap_bind {
    my ($opts, $act_name, $password) = @_;
    require Net::LDAP;
    my $ldap = Net::LDAP->new($opts->{url},
        timeout => $opts->{timeout},
        verify  => $opts->{verify} ? 'require' : 'none',
        $opts->{ca_file} ? (cafile => $opts->{ca_file}) : ()
    ) or return (0, "can't reach LDAP server: $@");
    (my $dn = $opts->{bind_dn}) =~ s/%s/$act_name/g;
    my $res = $ldap->bind($dn, password => $password);
    $ldap->disconnect;
    return (1) if !$res->code;
    return (0, 'LDAP: '.$res->error_name, $res->code == 49);
}

# is this name in the directory? returns (1, found) or (0, undef, reason).
# that's the entry at the bind DN, or a search under ldap_search_base. it's
# made as ldap_search_dn if that's set, and anonymously if not. either way,
# whoever looks has to be able to see every account: a name that's hidden
# from them looks free.
sub _ldap_exists {
    my ($opts, $act_name) = @_;
    require Net::LDAP;
    require Net::LDAP::Util;
    my $ldap = Net::LDAP->new($opts->{url},
        timeout => $opts->{timeout},
        verify  => $opts->{verify} ? 'require' : 'none',
        $opts->{ca_file} ? (cafile => $opts->{ca_file}) : ()
    ) or return (0, undef, "can't reach LDAP server: $@");
    if (length $opts->{dn}) {
        my $res = $ldap->bind($opts->{dn}, password => $opts->{password});
        if ($res->code) {
            $ldap->disconnect;
            return (0, undef, 'LDAP search bind: '.$res->error_name);
        }
    }
    my $res;

    # the entry at the bind DN. there being no such entry is an answer.
    if (length $opts->{entry}) {
        my $value = Net::LDAP::Util::escape_dn_value($act_name);
        (my $dn = $opts->{entry}) =~ s/%s/$value/g;
        $res = $ldap->search(
            base   => $dn,
            scope  => 'base',
            filter => '(objectClass=*)',
            attrs  => [ '1.1' ]
        );
        $ldap->disconnect;
        return (1, 1) if $res->count;
        return (1, 0) if $res->code == 32;          # noSuchObject
        return (0, undef, 'LDAP lookup: '.$res->error_name) if $res->code;
        return (1, 0);
    }

    # a search under ldap_search_base.
    my $value = Net::LDAP::Util::escape_filter_value($act_name);
    (my $filter = $opts->{filter}) =~ s/%s/$value/g;
    $res = $ldap->search(
        base      => $opts->{base},
        filter    => $filter,
        attrs     => [ '1.1' ],
        sizelimit => 1
    );
    $ldap->disconnect;
    return (1, 1) if $res->count;
    return (0, undef, 'LDAP search: '.$res->error_name) if $res->code;
    return (1, 0);
}

# returns (1, claims) or (0, reason).
sub _introspect {
    my ($opts, $token) = @_;
    require HTTP::Tiny;
    require JSON;
    my $http = HTTP::Tiny->new(
        timeout    => $opts->{timeout},
        verify_SSL => 1,
        $opts->{ca_file} ? (SSL_options => { SSL_ca_file => $opts->{ca_file} }) : ()
    );
    my $auth = encode_base64("$$opts{client_id}:$$opts{secret}", '');
    my $res = $http->post_form($opts->{url},
        { token => $token, token_type_hint => 'access_token' },
        { headers => {
            Authorization => "Basic $auth",
            Accept        => 'application/json'
        } }
    );
    return (0, "introspection: $$res{status} $$res{reason}")
        if !$res->{success};
    my $claims = eval { JSON::decode_json($res->{content}) };
    return (0, 'introspection: bad JSON') if ref $claims ne 'HASH';
    return (1, $claims);
}

###############
### RECORDS ###
################################################################################

# An account record is everything about one account that's synced with other
# servers: its row in account_passwords, and its certificates.
#
#   account     the name
#   hash        password hash, or undef
#   email       email address, or undef
#   added       UNIX time registered (or first known here)
#   changed     UNIX time the password last changed
#   ip          IP registered from, or undef
#   modified    UNIX time anything about it changed
#   origin      server it was registered on
#   by          the oper who registered it, for FREGISTER
#   setup       SHA-256 of its unused setup code, for FREGISTER
#   setup_expires   UNIX time the setup code stops working
#   certfps     [ [ fingerprint, time added ], ... ]
#
my @record_keys = qw(
    hash email added changed ip modified origin by setup setup_expires
);

# true if the account has a record here.
sub has_record {
    my $act_name = lc shift;
    return $passwords->rows(account => $act_name)->count;
}

# the names of all accounts with records here.
sub record_names {
    my %names = map { lc $_ => 1 }
        $passwords->rows->select('account'),
        $table->rows->select('account');
    return sort keys %names;
}

# all deletions: [ name, time, by ], ...
sub all_deleted {
    return map [ lc $_->{account}, $_->{deleted}, $_->{by} ],
        $deleted->rows->select_hash;
}

sub get_record {
    my $act_name = lc shift;
    my %row = $passwords->row(account => $act_name)->select_hash;
    my @certs = $table->rows(account => $act_name)->select_hash;
    return if !%row && !@certs;
    my %rec = (account => $act_name, map { $_ => $row{$_} } @record_keys);
    ($rec{added}) = sort { $a <=> $b } map $_->{added} // 0, @certs
        if !defined $rec{added};
    $rec{added} //= 0;
    $rec{modified} //= $rec{changed} // $rec{added};
    $rec{certfps} = [ map [ lc $_->{certfp}, $_->{added} ], @certs ];
    return \%rec;
}

# replace an account's record with this one.
sub save_record {
    my $rec = shift;
    my $act_name = lc $rec->{account};
    $passwords->rows(account => $act_name)->delete;
    $table->rows(account => $act_name)->delete;
    $passwords->insert(account => $act_name,
        map { $_ => $rec->{$_} } @record_keys);
    $table->insert(certfp => $_->[0], account => $act_name, added => $_->[1])
        foreach @{ $rec->{certfps} || [] };
    return 1;
}

# something about an account changed here. its record gets a newer modified
# time, which is always later than the last one (and than $after, if given)
# so that the other servers take it, and goes to them.
sub touch_record {
    my ($act_name, $after) = (lc shift, shift);
    my $rec = get_record($act_name) || {
        account => $act_name,
        added   => time,
        origin  => $me->name
    };
    my $old = $rec->{modified} // 0;
    $old = $after if defined $after && $after > $old;
    $rec->{modified} = time > $old ? time : $old + 1;
    save_record($rec);
    share_record($act_name);
}

# send a record to the other servers.
sub share_record {
    my $rec = get_record(shift) or return;
    broadcast(acctinfo => $rec);
}

# send a deletion to the other servers.
sub share_delete {
    my $act_name = lc shift;
    my ($when, $by) = $deleted->row(account => $act_name)
        ->select('deleted', 'by');
    return if !defined $when;
    broadcast(acctdel => $act_name, $when, $by);
}

# the time an account was deleted, if it was.
sub deleted_at {
    my ($when) = $deleted->rows(account => lc shift)->select('deleted');
    return $when;
}

# delete an account's record, keeping when and by whom.
sub apply_delete {
    my ($act_name, $when, $by) = @_;
    $act_name = lc $act_name;
    $passwords->rows(account => $act_name)->delete;
    $table->rows(account => $act_name)->delete;
    $deleted->rows(account => $act_name)->delete;
    $deleted->insert(account => $act_name, deleted => $when, by => $by);
    return 1;
}

# true if two records of the same name are the same registration: they were
# added at the same time on the same server.
sub same_registration {
    my ($a, $b) = @_;
    return $a->{added} == $b->{added} &&
        lc($a->{origin} // '') eq lc($b->{origin} // '');
}

# a record from another server. returns true if it was taken.
#
# the same registration is decided by which changed last. two registrations
# of a name, made on either side of a split, are decided by which is older,
# then by the name of the server each came from. a deletion wins over a
# record that hasn't changed since.
#
sub merge_record {
    my $new = shift;
    my $act_name = $new->{account} = lc $new->{account};

    # we have a deletion at least as new as it.
    my $when = deleted_at($act_name);
    return if defined $when && $when >= $new->{modified};

    # we have the same registration, changed as recently.
    my $old = get_record($act_name);
    if ($old && same_registration($old, $new)) {
        return if $old->{modified} >= $new->{modified};
    }

    # two different registrations of the same name.
    elsif ($old) {
        my $new_wins = $new->{added} < $old->{added} || (
            $new->{added} == $old->{added} &&
            lc($new->{origin} // '') lt lc($old->{origin} // '')
        );
        my $winner = $new_wins ? $new : $old;
        notice(account_conflict => $act_name,
            $old->{origin} // 'unknown', $new->{origin} // 'unknown',
            $winner->{origin} // 'unknown');
        return if !$new_wins;

        # anyone here who logged in to the losing one is logged out.
        foreach my $user (grep $_->is_local, logged_in_users($act_name)) {
            $user->server_notice(account => "Account \2$act_name\2 was ".
                'also registered elsewhere during a netsplit, earlier. '.
                'You have been logged out of it');
            $user->do_logout;
        }
    }

    save_record($new);
    $deleted->rows(account => $act_name)->delete;
    return 1;
}

# a deletion from another server. returns true if it was taken.
sub merge_delete {
    my ($act_name, $when, $by) = @_;
    $act_name = lc $act_name;

    # we have a newer record, or this deletion already.
    my $old = get_record($act_name);
    return if $old && $old->{modified} > $when;
    my $had = deleted_at($act_name);
    return if !$old && defined $had && $had >= $when;

    # the account goes, and anyone here logged in to it is logged out.
    apply_delete($act_name, $when, $by);
    $_->do_logout foreach grep $_->is_local, logged_in_users($act_name);
    L("Account $act_name was deleted by $by");
    return 1;
}

# true if account data may go over a link. it has to use TLS, unless the
# connect block says plaintext is fine with unsafe_plaintext_accounts.
sub may_sync {
    my $server = shift or return;
    my $conn = $server->conn;
    return 1 if $conn && $conn->{ssl};
    return conf([ 'connect', $server->name ], 'unsafe_plaintext_accounts');
}

##############
### CERTFP ###
################################################################################

# CERTFP                 list
# CERTFP ADD [fp]        add the current (or given) fingerprint
# CERTFP DEL fp          remove a fingerprint
sub ucmd_certfp {
    my ($user, $event, $sub, $fp) = @_;
    $sub = uc($sub // 'LIST');

    my $act = $user->{account} ? $user->{account}{name} : undef;
    if (!$act) {
        $user->server_notice(certfp => 'You must be logged in');
        return;
    }
    $act = lc $act;

    if ($sub eq 'LIST') {
        my @fps = $table->rows(account => $act)->select('certfp');
        $user->numeric(RPL_CERTFPLIST => $act, $_, 'certificate') for @fps;
        $user->numeric(RPL_ENDOFCERTFPS => $act);
        return 1;
    }

    $fp //= $user->{certfp} if $sub eq 'ADD';
    $fp = lc($fp // '');
    if ($fp !~ m/^[0-9a-f]{40,128}$/) {
        $user->server_notice(certfp => $sub eq 'ADD' && !length $fp ?
            'You are not using a TLS client certificate' :
            'That is not a certificate fingerprint');
        return;
    }

    if ($sub eq 'ADD') {
        if (grep { $_ eq $act } accounts_for_certfp($fp)) {
            $user->server_notice(certfp => 'That certificate is already on your account');
            return;
        }
        $table->insert(certfp => $fp, account => $act, added => time);
        touch_record($act);
        $user->server_notice(certfp => "Added $fp to $act");
        return 1;
    }

    if ($sub eq 'DEL') {
        my $rows = $table->rows(certfp => $fp, account => $act);
        if (!$rows->select('certfp')) {
            $user->server_notice(certfp => 'That certificate is not on your account');
            return;
        }
        $rows->delete;
        touch_record($act);
        $user->server_notice(certfp => "Removed $fp from $act");
        return 1;
    }

    $user->server_notice(certfp => 'Usage: CERTFP [LIST | ADD [fingerprint] | DEL fingerprint]');
    return;
}

####################
### REGISTRATION ###
################################################################################

# offer draft/account-registration, or stop offering it, and bring its value
# up to date. called at start and after each REHASH.
sub update_registration {
    my $name = 'draft/account-registration';
    if (aconf('register')) {
        $mod->set_capability_value($name, registration_cap_value());
        $mod->enable_capability($name);
    }
    else {
        $mod->disable_capability($name);
    }
    return 1;
}

# an email address is required unless the configuration says otherwise.
sub email_required { aconf_bool(register_email_req => 1) }

# the value of the draft/account-registration capability.
sub registration_cap_value {
    my @tokens = qw(before-connect custom-account-name);
    push @tokens, 'email-required' if email_required();
    push @tokens, 'min-password-length='.min_password();
    return join ',', @tokens;
}

sub min_password { aconf('register_min_password') || 8 }

# names nobody can register: anything ending in "serv", the services' nicks,
# the configured ones, and the accounts oper blocks give oper to. All of these
# may use * and ? wildcards.
sub is_reserved {
    my $act_name = shift;
    return 1 if is_oper_account($act_name);
    my @names = (
        '*Serv',
        conf('services', 'saslserv') || 'SaslServ',
        conf('services', 'nickserv') || 'NickServ',
        ref_to_list(aconf('register_reserved'))
    );
    return irc_match($act_name, grep { defined && length } @names);
}

# true if an oper block gives oper to the account. unlike the other reserved
# names, nothing overrides these: whoever got the account would be an oper.
sub is_oper_account {
    my $act_name = shift;
    my @names;
    foreach my $oper_name ($conf->names_of_block('oper')) {
        my %oper = $conf->hash_of_block([ 'oper', $oper_name ]);
        push @names, ref_to_list($oper{account});
    }
    return irc_match($act_name, grep { defined && length } @names);
}

# true if the account is known here: a record (a password or certificates,
# from any server), or someone logged in to it right now.
sub account_exists {
    my $act_name = shift;
    return 1 if has_record($act_name);
    return 1 if $table->rows(account => $act_name)->count;
    return scalar logged_in_users($act_name);
}

# users logged in to an account, on any server.
sub logged_in_users {
    my $act_name = shift;
    return grep {
        $_->{account} && lc $_->{account}{name} eq $act_name
    } $pool->all_users;
}

# true if the name was deleted too recently to be registered again. channel
# access lists and the like may still name it, so someone else taking it
# right away would step into them.
sub is_held {
    my $act_name = shift;
    my $days = aconf('delete_hold') // 30;
    my ($when) = $deleted->rows(account => $act_name)->select('deleted');
    return defined $when && $when > time - $days * 86400;
}

# the registration hook's options, if there is one.
sub hook_options {
    my $url = aconf('register_url');
    return if !length $url;
    return {
        url     => $url,
        secret  => aconf('register_secret'),
        timeout => aconf('register_timeout') || 10
    };
}

# with a directory, a name has to be checked against it before it's
# registered here, or someone could register a directory account's name and
# log in as it. that takes an LDAP lookup ($search, from ldap_search_options)
# or, if $hook_will_do, the hook. returns why it can't be, if it can't.
sub cant_ask_directory {
    my ($search, $hook_will_do) = @_;
    return if !has_directory() || $search;
    return if $hook_will_do && length aconf('register_url');
    return length aconf('ldap_url') ?
        'ldap_bind_dn is not a DN names can be looked up at, and neither '.
        'ldap_search_base nor register_url is set' :
        'an OAuth provider is configured, and register_url is not set to '.
        'check it for the name';
}

# true if this IP may register another account now. that counts accounts
# registered from it on any server, since registrations are synced with the
# address they came from, plus those still underway here.
sub ip_may_register {
    my $ip = shift;
    my $max = aconf('register_per_ip') // 3;
    my $since = time - (aconf('register_interval') // 3600);
    my $done = grep { ($_ // 0) > $since }
        $passwords->rows(ip => $ip)->select('added');
    my $underway = scalar @{ $registered_by{$ip} || [] };
    return $done + $underway < $max;
}

# Register an account for a local connection.
#
#   $conn       the connection registering
#   $act_name   the account name the client asked for
#   $email      email address, or undef
#   $password   the password
#   $reply      called with ($code, $account, $message); $code is SUCCESS, or
#               one of the FAIL REGISTER codes. $message may be from the hook.
#   $notice     called with a message from the hook to relay on success
#
sub register_account {
    my ($conn, $act_name, $email, $password, $reply, $notice) = @_;
    my $want = $act_name;
    my $fail = sub { $reply->(@_); return };

    # registration must be on, and over TLS unless that's turned off.
    return $fail->(TEMPORARILY_UNAVAILABLE => $want,
        'Account registration is not available on this server')
        if !aconf('register');

    # the directory has to be asked about the name.
    my $search = ldap_search_options();
    if (my $why = cant_ask_directory($search, 1)) {
        L("Registration refused: $why");
        return $fail->(TEMPORARILY_UNAVAILABLE => $want,
            'Account registration is not available on this server');
    }
    return $fail->(TEMPORARILY_UNAVAILABLE => $want,
        'You must be connected with TLS to register an account')
        if aconf_bool(register_tls_only => 1) && !$conn->{ssl};

    # one registration per connection, and not while logged in.
    my $user = $conn->user;
    my $logged_in = $user ? $user->{account} : $conn->{sasl_account};
    return $fail->(ALREADY_AUTHENTICATED => $want,
        'You are already logged in')
        if $logged_in;
    return $fail->(TEMPORARILY_UNAVAILABLE => $want,
        'You can only register one account per connection')
        if $conn->{account_registered} || $conn->{account_registering};

    # the account name.
    $act_name = valid_account($act_name);
    return $fail->(BAD_ACCOUNT_NAME => $want, 'Account names may only '.
        'have letters, numbers, ".", "_" and "-", up to 64 characters')
        if !$act_name;
    return $fail->(BAD_ACCOUNT_NAME => $act_name,
        'That account name is reserved')
        if is_reserved($act_name);
    return $fail->(ACCOUNT_EXISTS => $act_name,
        'That account already exists')
        if $registering{$act_name} || account_exists($act_name);
    return $fail->(BAD_ACCOUNT_NAME => $act_name,
        'That account was deleted recently and can\'t be registered yet')
        if is_held($act_name);

    # email and password.
    return $fail->(INVALID_EMAIL => $act_name,
        'An email address is required to register')
        if !length $email && email_required();
    return $fail->(INVALID_EMAIL => $act_name,
        'That is not a valid email address')
        if length $email && !looks_like_email($email);
    return $fail->(WEAK_PASSWORD => $act_name,
        'Passwords must be at least '.min_password().' characters')
        if length $password < min_password();

    # too many from this IP.
    my $ip = $conn->{ip};
    return $fail->(TEMPORARILY_UNAVAILABLE => $act_name,
        'Too many accounts have been registered from your address. '.
        'Try again later')
        if !ip_may_register($ip);

    # the hook, if any, then the hash, in the worker. this counts toward the
    # IP limit now, so that many connections at once can't get around it.
    my $hook = hook_options();
    my $info = {
        account => $act_name,
        email   => length $email ? $email : undef,
        ip      => $ip,
        server  => $me->name
    };
    my $when = time;
    push @{ $registered_by{$ip} }, $when;
    $registering{$act_name} = 1;
    $conn->{account_registering} = 1;
    weaken(my $weak_conn = $conn);

    work(register => [ $hook, $info, $password, $search ], sub {
        my ($err, $ok, $code_or_hash, $message, $why) = @_;
        my $conn = $weak_conn;
        delete $registering{$act_name};
        delete $conn->{account_registering} if $conn;
        my $gone = !$conn || $conn->{goodbye};

        # it's no longer underway. if it worked, its record counts toward
        # the IP limit from now on.
        my $times = $registered_by{$ip} || [];
        my ($i) = grep { $times->[$_] == $when } 0 .. $#$times;
        splice @$times, $i, 1 if defined $i;
        delete $registered_by{$ip} if !@$times;

        # it didn't work out.
        if ($err || !$ok || account_exists($act_name)) {
            my $code = $err ? 'TEMPORARILY_UNAVAILABLE' :
                !$ok ? $code_or_hash : 'ACCOUNT_EXISTS';
            L("Registration of $act_name failed: $code".
                ($why ? " ($why)" : ''));
            return if $gone;
            return $reply->($code, $act_name, length $message ? $message :
                $code eq 'ACCOUNT_EXISTS'  ? 'That account already exists' :
                $code eq 'TEMPORARILY_UNAVAILABLE' ?
                    'Account registration is temporarily unavailable' :
                    'The account could not be registered'
            );
        }

        # it's ours. it's kept even if the client left in the meantime,
        # since the hook may have already created it elsewhere.
        $passwords->insert(
            account  => $act_name,
            hash     => $code_or_hash,
            email    => $info->{email},
            added    => time,
            changed  => time,
            ip       => $ip,
            modified => time,
            origin   => $me->name
        );
        $deleted->rows(account => $act_name)->delete;
        share_record($act_name);
        L("Registered account $act_name from $ip");
        return if $gone;

        # log in, as SASL would.
        $conn->{account_registered} = 1;
        $reply->(SUCCESS => $act_name, 'Account registered');
        login_conn($conn, $act_name);
        $notice->($message) if length $message && $notice;
    });
    return 1;
}

sub looks_like_email {
    my $email = shift // return;
    return $email =~ m/^[^\s\@]+\@[^\s\@]+\.[^\s\@]+$/;
}

# a message from the hook, safe to send on one line.
sub clean_message {
    my $msg = shift // return;
    $msg =~ s/[\x00-\x1f\x7f]+/ /g;
    return substr $msg, 0, 400;
}

# REGISTER {<account> | *} {<email> | *} <password>
sub rcmd_register {
    my ($conn, $event, $act_name, $email, $password) = @_;
    my $nick = $conn->user ? $conn->user->{nick} : $conn->{nick};
    my $reply = sub {
        my ($code, $act, $msg) = @_;
        $msg = clean_message($msg);
        return $conn->sendme(message->new(
            command  => 'REGISTER',
            params   => [ 'SUCCESS', $act, $msg ],
            sentinel => 1
        )) if $code eq 'SUCCESS';
        reg_fail($conn, REGISTER => $code, $act, $msg);
    };

    # the account named for the nick.
    if ($act_name eq '*') {
        return $reply->(NEED_NICK => '*', 'You must choose a nickname first')
            if !length $nick;
        $act_name = $nick;
    }
    $email = undef if $email eq '*';

    register_account($conn, $act_name, $email, $password, $reply, sub {
        $conn->server_notice(register => clean_message(shift));
    });
}

# VERIFY {<account> | *} <code>
# registrations complete right away, so no code is ever waiting.
sub rcmd_verify {
    my ($conn, $event, $act_name) = @_;
    reg_fail($conn, VERIFY => INVALID_CODE => $act_name,
        'No registration is waiting to be verified');
}

# FAIL REGISTER/VERIFY. clients with the capability get FAIL even without
# standard-replies; others get a notice.
sub reg_fail {
    my ($conn, @args) = @_;
    return $conn->_send_std(FAIL => @args)
        if $conn->has_cap('draft/account-registration');
    $conn->sendfail(@args);
}

#################
### FREGISTER ###
################################################################################

# days a setup code works for.
sub setup_days { aconf('setup_code_days') // 7 }

# FREGISTER <account> [email]
sub ucmd_fregister {
    my ($user, $event, $act_name, $email) = @_;
    return fregister_account($user, $act_name, $email, replier($user));
}

# an oper registers an account for someone. it goes through the same checks
# as REGISTER, except the per-address limits; opers with fregister_reserved
# may also take reserved and recently deleted names, but not those oper blocks
# give oper to, and nothing overrides a name the directory has.
#
# the account gets no password. its owner sets one with a one-time setup code
# (NickServ SETPASS) that the oper hands on. if logins go through a directory
# and the registration hook answered with a message (its setup link), that's
# handed on instead. an account registered this way and never set up gets a
# new code if it's registered again.
sub fregister_account {
    my ($user, $want, $email, $say) = @_;
    my $by = $user->notice_info." on $$user{server}{name}";
    my $override = $user->has_flag('fregister_reserved');
    my $fail = sub { $say->(shift); return };

    my $act_name = valid_account($want);
    return $fail->('Account names may only have letters, numbers, ".", "_" '.
        'and "-", up to 64 characters')
        if !$act_name;
    $email = undef if !length $email || $email eq '*';
    return $fail->('That is not a valid email address')
        if defined $email && $email !~ m/^[^\s\@]+\@[^\s\@]+\.[^\s\@]+$/;

    # one registered this way that was never set up: a new code.
    my %row = $passwords->row(account => $act_name)->select_hash;
    my $again = %row && !defined $row{hash} && defined $row{setup};

    # the name.
    return $fail->("\2$act_name\2 is named in an oper block, so it can't be ".
        'registered from IRC')
        if !$again && is_oper_account($act_name);
    return $fail->("\2$act_name\2 is reserved. The \2fregister_reserved\2 ".
        'oper flag overrides that')
        if !$again && !$override && is_reserved($act_name);
    return $fail->("\2$act_name\2 already exists")
        if $registering{$act_name} || (!$again && account_exists($act_name));
    return $fail->("\2$act_name\2 was deleted recently and can't be ".
        "registered yet. The \2fregister_reserved\2 oper flag overrides that")
        if !$again && !$override && is_held($act_name);

    # the code is used with NickServ SETPASS.
    return $fail->("$act_name would need a setup code, but there's no ".
        'NickServ here to use it with')
        if !$nickserv && (!has_directory() || !hook_options() || $again);

    # the directory has to be asked about the name. a new code doesn't go to
    # the hook again, which has already said yes to the name.
    my $hook   = $again ? undef : hook_options();
    my $search = ldap_search_options();
    if (my $why = cant_ask_directory($search, !$again)) {
        L("Registration of $act_name by $by refused: $why");
        return $fail->("\2$act_name\2 can't be registered: the directory ".
            "can't be asked about the name. The log says why");
    }

    my $info = {
        account => $act_name,
        email   => $email,
        ip      => undef,
        server  => $me->name,
        by      => $by
    };
    $registering{$act_name} = 1;
    work(fregister => [ $hook, $info, $search ], sub {
        my ($err, $ok, $code, $message, $why) = @_;
        delete $registering{$act_name};

        # it didn't work out, or someone else got there first.
        my %now = $passwords->row(account => $act_name)->select_hash;
        my $changed = $again ?
            !(%now && !defined $now{hash} && defined $now{setup}) :
            account_exists($act_name);
        if ($err || !$ok || $changed) {
            $code = $err ? 'TEMPORARILY_UNAVAILABLE' :
                !$ok ? $code : 'ACCOUNT_EXISTS';
            L("Registration of $act_name by $by failed: $code".
                ($why ? " ($why)" : ''));
            return $say->("Can't register \2$act_name\2: ".(
                length $message                ? clean_message($message) :
                $code eq 'ACCOUNT_EXISTS'      ? 'That account already exists' :
                $code eq 'TEMPORARILY_UNAVAILABLE' ?
                    'The directory or registration hook could not be asked' :
                    'The account could not be registered'
            ));
        }

        # the hook's link is enough if the directory is where they'll log in.
        # otherwise they need a code to set a local password with.
        my $link = clean_message($message);
        my $setup_code = length $link && has_directory() ? undef :
            unpack('H*', utils::random_bytes(10));
        my $expires = time + setup_days() * 86400;
        my %setup = defined $setup_code ? (
            setup         => sha256_hex($setup_code),
            setup_expires => $expires
        ) : ();

        # the record goes to the other servers, setup code and all, so that
        # its owner can set the password on any of them.
        if ($again) {
            $passwords->rows(account => $act_name)->update(
                %setup,
                defined $email ? (email => $email) : ()
            );
            touch_record($act_name);
        }
        else {
            $passwords->insert(
                account  => $act_name,
                email    => $email,
                added    => time,
                by       => $by,
                modified => time,
                origin   => $me->name,
                %setup
            );
            $deleted->rows(account => $act_name)->delete;
            share_record($act_name);
        }
        my $how = $again ? 'new setup code' :
            defined $setup_code ? 'setup code' : 'setup link from the hook';
        notice(account_fregister => $user->notice_info, $act_name, $how);

        $say->($again ? "New setup code for \2$act_name\2; the old one no ".
            'longer works' : "Account \2$act_name\2 registered");
        $say->("The registration hook says: $link")
            if length $link;
        $say->("Setup code: \2$setup_code\2, good until ".fmt_time($expires).
            ". Give it to the account's owner, who sets a password with ".
            "\2/msg $$nickserv{nick} SETPASS $act_name $setup_code ".
            "<password>\2")
            if defined $setup_code && $nickserv;
    });
    return 1;
}

# SETPASS <account> <code> <password>
# the owner of an account an oper registered sets its password with the
# setup code, and is logged in to it.
sub set_up_account {
    my ($user, $act_name, $code, $password, $say) = @_;
    $act_name = valid_account($act_name);
    my ($setup, $expires) = $act_name ?
        $passwords->row(account => $act_name)->select('setup', 'setup_expires') :
        ();
    if (!defined $setup || sha256_hex(lc($code // '')) ne $setup) {
        $say->('That is not a setup code for that account');
        return;
    }
    if (($expires // 0) <= time) {
        $say->('That setup code has expired. Ask an IRC operator for a new one');
        return;
    }
    if (length $password < min_password()) {
        $say->('Passwords must be at least '.min_password().' characters');
        return;
    }
    weaken(my $weak = $user);
    work(hash_password => [ $password ], sub {
        my ($err, $hash) = @_;
        if ($err) {
            $say->("Your password couldn't be set. Try again later");
            return;
        }

        # the code may have been used, replaced or deleted meanwhile.
        my ($now) = $passwords->row(account => $act_name)->select('setup');
        if (!defined $now || $now ne $setup) {
            $say->('That is not a setup code for that account');
            return;
        }
        $passwords->rows(account => $act_name)->update(
            hash          => $hash,
            changed       => time,
            setup         => undef,
            setup_expires => undef
        );
        $deleted->rows(account => $act_name)->delete;
        touch_record($act_name);
        my $user = $weak;
        notice(account_setup => $act_name,
            $user ? $user->notice_info : 'someone who has since left');
        return if !$user;

        # log in, as SASL would.
        $say->("The password for \2$act_name\2 is set. You are now logged in");
        my $old = $user->{account} ? lc $user->{account}{name} : '';
        return login_conn($user->conn, $act_name) if $user->conn;
        $user->do_login($act_name) if $old ne $act_name;
    });
    return 1;
}

######################
### ADMINISTRATION ###
################################################################################

my $list_max = 100;     # most accounts LIST shows at once

# a function which sends a user lines, as server notices, or as notices from
# NickServ if $via_nickserv. it does nothing once the user is gone.
sub replier {
    my ($user, $via_nickserv) = @_;
    weaken($user);
    return sub {
        my $line = shift;
        return if !$user;
        return $user->server_notice(accounts => $line) if !$via_nickserv;
        $user->do_privmsgnotice(notice => $nickserv, $line, force => 1)
            if $nickserv;
        return;
    };
}

sub fmt_time {
    my $time = shift // return 'an unknown time';
    return strftime('%Y-%m-%d %H:%M:%S UTC', gmtime $time);
}

# the oper blocks which list an account, as oper_by_account matches them.
sub oper_blocks_for {
    my $act_name = shift;
    return grep {
        my %oper = $conf->hash_of_block([ 'oper', $_ ]);
        grep { lc $_ eq $act_name } ref_to_list($oper{account});
    } sort $conf->names_of_block('oper');
}

# ACCOUNTS LIST [mask]
# ACCOUNTS SHOW <account>
# ACCOUNTS DELETE <account>
sub ucmd_accounts {
    my ($user, $event, $sub, $arg) = @_;
    $sub = uc($sub // 'LIST');
    my $say = replier($user);
    return list_accounts($user, $arg, $say) if $sub eq 'LIST';
    if (($sub eq 'SHOW' || $sub eq 'DELETE') && length $arg) {
        my $act_name = valid_account($arg);
        return $say->('That is not a valid account name') if !$act_name;
        return show_account($user, $act_name, $say) if $sub eq 'SHOW';
        return delete_account($user, $act_name, $say);
    }
    $say->('Usage: ACCOUNTS [LIST [mask] | SHOW <account> | DELETE <account>]');
    return;
}

# the accounts known here whose names match a mask: those with a local
# password or certificates, and those someone is logged in to right now.
# accounts only in the directory can't be listed, since juno can't ask it
# for every name.
sub list_accounts {
    my ($user, $mask, $say) = @_;
    $mask = '*' if !length $mask;
    notice(account_list => $user->notice_info, $mask);

    my %acts;
    foreach my $row ($passwords->rows->select_hash) {
        my $act = $acts{ lc $row->{account} } ||= {};
        $act->{password}++ if defined $row->{hash};
        $act->{setup} = $row->{setup_expires} > time ? 'pending' : 'expired'
            if defined $row->{setup};
    }
    $acts{ lc $_ }{certs}++    for $table->rows->select('account');
    $acts{ lc $_->{account}{name} }{online}++
        for grep { $_->{account} } $pool->all_users;
    my @names = grep { irc_match($_, $mask) } sort keys %acts;
    my @shown = @names > $list_max ? @names[0 .. $list_max - 1] : @names;

    foreach my $name (@shown) {
        my $act = $acts{$name};
        my @how;
        push @how, 'password' if $act->{password};
        push @how, "not set up, setup code $$act{setup}" if $act->{setup};
        push @how, $act->{certs} == 1 ?
            '1 certificate' : "$$act{certs} certificates"
            if $act->{certs};
        push @how, has_directory() ? 'directory' : 'nothing stored here'
            if !@how;
        my $line = "\2$name\2: ".join(', ', @how);
        $line .= "; logged in from $$act{online} client".
            ($act->{online} == 1 ? '' : 's')
            if $act->{online};
        $say->($line);
    }

    $say->('... and '.(@names - @shown).' more. Use a narrower mask')
        if @names > @shown;
    $say->(scalar(@names).' account'.(@names == 1 ? '' : 's').
        " matching \2$mask\2");
    $say->('Accounts that are only in the directory are listed only while '.
        'someone is logged in to them')
        if has_directory();
    return 1;
}

# everything known about one account.
sub show_account {
    my ($user, $act_name, $say) = @_;
    notice(account_show => $user->notice_info, $act_name);

    my %pw    = $passwords->row(account => $act_name)->select_hash;
    my @certs = $table->rows(account => $act_name)->select_hash;
    my @users = logged_in_users($act_name);
    my @opers = oper_blocks_for($act_name);
    my ($when, $by) = $deleted->row(account => $act_name)
        ->select('deleted', 'by');

    if (!%pw && !@certs && !@users && !defined $when && !has_directory()) {
        $say->("No account \2$act_name\2 is known here");
        return;
    }

    # the account's own details, then the directory, then the network.
    my @before = ("Account \2$act_name\2");
    my $on = length $pw{origin} ? " on $pw{origin}" : '';
    if (%pw && length $pw{by}) {
        push @before, 'Registered: '.fmt_time($pw{added})." by $pw{by}";
    }
    elsif (%pw && length $pw{ip}) {
        push @before, 'Registered: '.fmt_time($pw{added})." from $pw{ip}$on";
    }
    elsif (defined $pw{hash}) {
        push @before, 'Local password since: '.fmt_time($pw{added}).$on;
    }
    if (!defined $pw{hash}) {
        push @before, 'Local password: '.(
            !defined $pw{setup}             ? 'none' :
            $pw{setup_expires} > time       ?
                'not set; setup code good until '.fmt_time($pw{setup_expires}) :
                'not set; setup code expired '.fmt_time($pw{setup_expires})
        );
    }
    push @before, 'Password changed: '.fmt_time($pw{changed})
        if defined $pw{hash} && $pw{changed} &&
        $pw{changed} != ($pw{added} // 0);
    push @before, 'Email: '.(length $pw{email} ? $pw{email} : 'none');
    push @before, 'Certificates: '.(@certs ? scalar @certs : 'none');
    push @before, "Certificate: $$_{certfp}, added ".fmt_time($_->{added})
        foreach @certs;

    my @after = 'Logged in: '.(@users ?
        scalar(@users).' client'.(@users == 1 ? '' : 's').': '.
        join(', ', map { "$$_{nick} ($$_{server}{name})" } @users) : 'no');
    push @after, 'Oper blocks: '.(@opers ? join(', ', @opers) : 'none');
    push @after, 'Deleted: '.fmt_time($when).", by $by"
        if defined $when;
    push @after, "End of account \2$act_name\2";

    my $show = sub { $say->($_) foreach @before, @_, @after };
    return $show->() if !has_directory();

    # ask the directory, if it can be asked.
    my $search = ldap_search_options()
        or return $show->("Directory: can't be looked up from here");
    work(exists => [ $search, $act_name ], sub {
        my ($err, $asked, $found, $why) = @_;
        $show->('Directory: '.(
            $err     ? "couldn't be asked" :
            !$asked  ? "couldn't be asked ($why)" :
            $found   ? 'has it' : "doesn't have it"
        ));
    });
    return 1;
}

# delete an account. its local password and certificates go, and everyone
# logged in to it is logged out, everywhere. the name is held back from
# registration for a while (see is_held). with a registration hook, the hook
# is asked to remove it from the directory too.
sub delete_account {
    my ($user, $act_name, $say) = @_;
    my $record = get_record($act_name);
    my @users = logged_in_users($act_name);
    if (!$record && !@users) {
        $say->("No account \2$act_name\2 is known here");
        return;
    }

    # it goes here and on the other servers, and everyone logged in to it is
    # logged out. servers that are split now are dealt with when they come
    # back (on_end_burst). the deletion has to be newer than the record for
    # the other servers to take it.
    my $when = time;
    $when = $record->{modified} if $record && $record->{modified} > $when;
    my $by = $user->notice_info." on $$user{server}{name}";
    $_->do_logout foreach @users;
    apply_delete($act_name, $when, $by);
    share_delete($act_name);
    $markers->rows(account => $act_name)->delete;
    M::ReadMarker::forget_account($act_name)
        if defined &M::ReadMarker::forget_account;
    gnotice(account_delete => $user->notice_info, $act_name, scalar @users);
    $say->("Account \2$act_name\2 deleted; ".scalar(@users).
        ' client'.(@users == 1 ? '' : 's').' logged out');

    # the directory. without a hook, it's left there if there is one.
    my $hook = hook_options();
    if (!$hook) {
        return 1 if !has_directory();
        my $why = 'left in the directory: there is no registration hook '.
            'to remove it with, so it can still log in there';
        notice(account_directory => $act_name, $why);
        $say->("\2$act_name\2 was $why");
        return 1;
    }
    work(unregister => [ $hook, {
        account => $act_name,
        server  => $me->name
    } ], sub {
        my ($err, $ok, $message) = @_;
        my $result = $ok ? 'removed from the directory' :
            'left in the directory: '.(clean_message($message) //
            $err // 'the hook failed');
        notice(account_directory => $act_name, $result);
        $say->("\2$act_name\2 was $result");
    });
    return 1;
}

# an account's owner deletes it, giving the password again.
sub drop_own_account {
    my ($user, $act_name, $password, $say) = @_;
    my $mine = $user->{account} ? lc $user->{account}{name} : '';
    if ($mine ne $act_name) {
        $say->('You can only delete the account you are logged in to');
        return;
    }
    my $hash = local_hash($act_name);
    my $ldap = ldap_options();
    if (!defined $hash && !$ldap) {
        $say->('Your account has no password to check. '.
            'Ask an IRC operator to delete it');
        return;
    }
    weaken(my $weak = $user);
    work(check_password => [ $hash, $ldap, $act_name, $password ], sub {
        my ($err, $ok) = @_;
        my $user = $weak or return;
        if ($err) {
            $say->("Your password couldn't be checked. Try again later");
            return;
        }
        if (!$ok) {
            notice(account_delete_fail => $user->notice_info, $act_name);
            $say->('Wrong password');
            return;
        }
        delete_account($user, $act_name, $say)
            if $user->{account} && lc $user->{account}{name} eq $act_name;
    });
    return 1;
}

# a server finished its burst. anyone it brought who is logged in to a
# deleted account was logged in before it split, and is logged out. (a login
# through the directory since then would have taken the name off the deleted
# list.) that waits until the current message is handled: our own burst to
# the server may still be about to go, and until it has, nothing we send
# reaches the server.
sub on_end_burst { $::loop->later(\&logout_deleted) }

sub logout_deleted {
    my %was_deleted;
    foreach my $user ($pool->all_users) {
        next if !$user->{account};
        my $act_name = lc $user->{account}{name};
        $was_deleted{$act_name} //=
            $deleted->rows(account => $act_name)->count;
        next if !$was_deleted{$act_name};
        L("Logging $$user{nick} out of deleted account $act_name");
        $user->do_logout;
    }
}

####################
### READ MARKERS ###
################################################################################

# ReadMarker keeps the accounts' read markers here, since this server has the
# accounts. targets are irc_lc'd; times are server-time timestamps, which sort
# in time order as strings.

# an account's read marker for a target, or undef.
sub read_marker {
    my ($act_name, $target) = @_;
    my ($time) = $markers->row(account => $act_name, target => $target)
        ->select('time');
    return $time;
}

# set an account's read marker for a target.
sub set_read_marker {
    my ($act_name, $target, $time) = @_;
    $markers->row(account => $act_name, target => $target)
        ->insert_or_update(time => $time);
    return 1;
}

# all of an account's read markers, as target => time.
sub read_markers {
    my $act_name = shift;
    return map { $_->{target} => $_->{time} }
        $markers->rows(account => $act_name)->select_hash('target', 'time');
}

# forget an account's read markers.
sub delete_read_markers {
    my $act_name = shift;
    $markers->rows(account => $act_name)->delete;
    return 1;
}

################
### NICKSERV ###
################################################################################

# NickServ is for clients without draft/account-registration: REGISTER, and
# SET PASSWORD for anyone logged in. it only exists if the nick is free.
sub create_nickserv {
    my $nick = conf('services', 'nickserv') || 'NickServ';
    my $existing = $pool->lookup_user_nick($nick);
    if ($existing && !$existing->{account_nickserv}) {
        L("Not creating $nick: it is in use by ".$existing->full);
        return;
    }
    $nickserv = $mod->add_user('nickserv',
        nick  => $nick,
        ident => 'NickServ',
        cloak => $me->name,
        real  => 'Account services',
        modes => [ 'service' ],
        fake_local => 1
    ) or return;
    $nickserv->{account_nickserv} = 1;
    $nickserv->set_mode('service');
    $nickserv->delete_callback(privmsg => 'account.nickserv');
    $nickserv->on(privmsg => \&on_nickserv_privmsg, 'account.nickserv');
    weaken($nickserv);
    return $nickserv;
}

sub on_nickserv_privmsg {
    my ($ns, $event, $source, $message) = @_;
    return if !$source->isa('user') || $source->{fake};

    # NickServ's own messages. anything from the hook goes through
    # clean_message first, but these have formatting to keep.
    my $reply = sub {
        $source->do_privmsgnotice(notice => $ns, shift, force => 1);
    };

    # a password is the rest of the line, spaces and all, but not the
    # whitespace around it, which is more likely a slip than meant.
    my ($cmd, $rest) = split ' ', $message // '', 2;
    $cmd  = uc($cmd // '');
    $rest = '' if !defined $rest;
    $rest =~ s/\s+$//;

    # only clients on this server; their connection is what registers.
    my $conn = $source->conn;
    if (!$conn && ($cmd eq 'REGISTER' || $cmd eq 'SET')) {
        return $reply->("Use \2$cmd\2 on ".$me->name);
    }

    # REGISTER <password> <email>, or [email] where it's optional.
    # with no email, the password can have spaces. with one, it can't: there
    # would be no telling where the password ends, so that's refused rather
    # than registered with a password the user didn't mean.
    my $usage = 'REGISTER <password> '.(email_required() ? '<email>' : '[email]');
    if ($cmd eq 'REGISTER') {
        my @words = split ' ', $rest;
        return $reply->("Usage: \2$usage\2")
            if !@words;
        my ($password, $email) = ($rest);
        if (@words > 1 && grep { looks_like_email($_) } @words) {
            return $reply->("Usage: \2$usage\2. If your password has ".
                "spaces, register with \2/QUOTE REGISTER * <email> ".
                ":<password>\2 instead")
                if @words != 2 || looks_like_email($words[0]);
            ($password, $email) = @words;
        }
        my $act = $source->{nick};
        return register_account($conn, $act, $email, $password, sub {
            my ($code, $act, $msg) = @_;
            $reply->($code eq 'SUCCESS' ?
                "Account \2$act\2 registered. You are now logged in" :
                "Can't register \2$act\2: ".clean_message($msg));
        }, sub { $reply->(clean_message(shift)) });
    }

    # SET PASSWORD <password>
    my ($set, $password) = split ' ', $rest, 2;
    if ($cmd eq 'SET' && uc($set // '') eq 'PASSWORD') {
        my $act = $source->{account} ? lc $source->{account}{name} : undef;
        return $reply->('You must be logged in to set a password')
            if !$act;
        return $reply->("Usage: \2SET PASSWORD <password>\2")
            if !length $password;
        return $reply->('Passwords must be at least '.min_password().
            ' characters')
            if length $password < min_password();
        weaken(my $weak = $source);
        return work(hash_password => [ $password ], sub {
            my ($err, $hash) = @_;
            if ($err) {
                $weak->do_privmsgnotice(notice => $ns,
                    "Your password couldn't be changed. Try again later",
                    force => 1) if $weak;
                return;
            }
            if (has_record($act)) {
                $passwords->rows(account => $act)->update(
                    hash => $hash, changed => time,
                    setup => undef, setup_expires => undef
                );
            }
            else {
                $passwords->insert(account => $act, hash => $hash,
                    added => time, changed => time, origin => $me->name);
            }
            touch_record($act);
            L("Local password for $act changed");
            $weak->do_privmsgnotice(notice => $ns,
                "The password for \2$act\2 has been changed",
                force => 1) if $weak;
        });
    }

    # DROP <account> <password>, for the account's owner
    # LIST [mask], INFO <account> and DROP <account>, for opers
    my $is_admin = $source->is_mode('ircop') && $source->has_flag('accounts');
    if ($cmd eq 'LIST' || $cmd eq 'INFO' || $cmd eq 'DROP') {
        my ($arg, $password) = split ' ', $rest, 2;
        my $say = replier($source, 1);
        my $act_name = $cmd eq 'LIST' ? undef : valid_account($arg);
        return $reply->('That is not a valid account name')
            if $cmd ne 'LIST' && length $arg && !$act_name;
        return drop_own_account($source, $act_name, $password, $say)
            if $cmd eq 'DROP' && length $password;
        return $say->("You need the \2accounts\2 oper flag for $cmd. To ".
            "delete your own account: \2DROP <account> <password>\2")
            if !$is_admin;
        return list_accounts($source, $arg, $say) if $cmd eq 'LIST';
        return $reply->("Usage: \2$cmd <account>\2") if !$act_name;
        return show_account($source, $act_name, $say) if $cmd eq 'INFO';
        return delete_account($source, $act_name, $say);
    }

    # SETPASS <account> <code> <password>, with the code from FREGISTER
    if ($cmd eq 'SETPASS') {
        my ($act, $code, $password) = split ' ', $rest, 3;
        my $say = replier($source, 1);
        return $say->("Usage: \2SETPASS <account> <setup code> <password>\2")
            if !length $password;
        return set_up_account($source, $act, $code, $password, $say);
    }

    # FREGISTER <account> [email], for opers
    my $can_fregister = $source->is_mode('ircop') &&
        $source->has_flag('fregister');
    if ($cmd eq 'FREGISTER') {
        my ($act, $email) = split ' ', $rest;
        my $say = replier($source, 1);
        return $say->("You need the \2fregister\2 oper flag for FREGISTER")
            if !$can_fregister;
        return $say->("Usage: \2FREGISTER <account> [email]\2")
            if !length $act;
        return fregister_account($source, $act, $email, $say);
    }

    $reply->("\2$usage\2 registers an account named ".
        "for your nick and logs you in.");
    $reply->("\2SET PASSWORD <password>\2 sets your account's password. ".
        "You must be logged in.");
    $reply->("\2SETPASS <account> <setup code> <password>\2 sets the ".
        "password of an account an IRC operator registered for you, and ".
        "logs you in.");
    $reply->("\2FREGISTER <account> [email]\2 registers an account for ".
        "someone, who sets its password with the setup code you're given.")
        if $can_fregister;
    $reply->("\2DROP <account> <password>\2 deletes your account. ".
        "You must be logged in to it.");
    $reply->("\2LIST [mask]\2, \2INFO <account>\2 and \2DROP <account>\2 ".
        "list, show and delete accounts.")
        if $is_admin;
    $reply->("Clients can also use \2REGISTER\2 (draft/account-registration)".
        ", and \2CERTFP\2 to log in with a TLS certificate.");
}

$mod
