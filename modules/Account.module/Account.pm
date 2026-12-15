# Copyright (c) 2026, Mitchell Cooper
#
# Account.pm
#
# @name:            'Account'
# @package:         'M::Account'
# @description:     'built-in account services backed by an identity provider'
#
# @depends.bases+   'AddUser', 'UserCommands', 'UserNumerics', 'RegistrationCommands', 'Capabilities'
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
# The agent is a virtual user (SaslServ by default) with umode +S. Clients on
# this server talk to it directly. Clients on other servers reach it the usual
# way, through SASL messages over JELP or TS6 (ENCAP SASL), so a charybdis or
# solanum server linked to juno can use it just like it would use Atheme.
#
package M::Account;

use warnings;
use strict;
use 5.010;

use MIME::Base64;
use IO::Async::Function;
use Digest::SHA qw(hmac_sha256_hex);
use Scalar::Util qw(weaken);
use utils qw(conf broadcast ref_to_list irc_match);

our ($api, $mod, $pool, $conf, $me);

our (
    $agent,         # the SaslServ virtual user
    $nickserv,      # the NickServ virtual user, if the nick was free
    $worker,        # IO::Async::Function which talks to the identity provider
    $table,         # Evented::Database certfp table
    $passwords,     # Evented::Database local password table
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
    }
);

# Evented::Database certfp table format
my @certfp_format = (
    certfp  => 'TEXT COLLATE NOCASE',   # fingerprint, as in $conn->{certfp}
    account => 'TEXT COLLATE NOCASE',   # account name
    added   => 'INTEGER'                # UNIX time added
);

# Evented::Database password table format
my @password_format = (
    account => 'TEXT COLLATE NOCASE',   # account name
    hash    => 'TEXT',                  # PHC string: $argon2id$... or $pbkdf2-sha256$...
    email   => 'TEXT',                  # email given at registration, if any
    added   => 'INTEGER',               # UNIX time registered
    changed => 'INTEGER'                # UNIX time the password last changed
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
        modes => [ 'service' ]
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

    # local client
    if (my $conn = $s->{conn}) {
        login_conn($conn, $act_name);
        $conn->numeric('RPL_SASLSUCCESS');
        delete $conn->{sasl_failures};
        delete $conn->{sasl_agent};
        $conn->{sasl_complete} = 1;
        return 1;
    }

    # remote client. its server applies the login, then hears we're done.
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

# POST the registration to the hook. returns (1, undef, message) or
# (0, code, message, reason to log).
sub _register_hook {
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
        return (0, 'TEMPORARILY_UNAVAILABLE', undef, "hook: $why");
    }
    my $message = $answer->{message};
    return (1, undef, $message) if $answer->{ok} && $res->{success};
    my $code = $answer->{code} // '';
    $code = 'TEMPORARILY_UNAVAILABLE' if !$hook_codes{$code};
    return (0, $code, $message);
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
    my @names = (
        '*Serv',
        conf('services', 'saslserv') || 'SaslServ',
        conf('services', 'nickserv') || 'NickServ',
        ref_to_list(aconf('register_reserved'))
    );
    foreach my $oper_name ($conf->names_of_block('oper')) {
        my %oper = $conf->hash_of_block([ 'oper', $oper_name ]);
        push @names, ref_to_list($oper{account});
    }
    return irc_match($act_name, grep { defined && length } @names);
}

# true if the account is known here: a local password, a certificate, or
# someone logged in to it right now.
sub account_exists {
    my $act_name = shift;
    return 1 if defined local_hash($act_name);
    return 1 if $table->rows(account => $act_name)->count;
    return scalar grep {
        $_->{account} && lc $_->{account}{name} eq $act_name
    } $pool->all_users;
}

# true if this IP may register another account now.
sub ip_may_register {
    my $ip = shift;
    my $max = aconf('register_per_ip') // 3;
    my $since = time - (aconf('register_interval') // 3600);
    my $times = $registered_by{$ip} ||= [];
    @$times = grep { $_ > $since } @$times;
    delete $registered_by{$ip} if !@$times;
    return @$times < $max;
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

    # with a directory, a name has to be checked against it before it's
    # registered here, or someone could register a directory account's name
    # and log in as it. that takes an LDAP lookup or the hook.
    my $search = ldap_search_options();
    if (has_directory() && !$search && !length aconf('register_url')) {
        L(length aconf('ldap_url') ?
          'Registration refused: ldap_bind_dn is not a DN names can be '.
          'looked up at, and neither ldap_search_base nor register_url is set' :
          'Registration refused: an OAuth provider is configured, and '.
          'register_url is not set to check it for the name');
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

    # email and password.
    return $fail->(INVALID_EMAIL => $act_name,
        'An email address is required to register')
        if !length $email && email_required();
    return $fail->(INVALID_EMAIL => $act_name,
        'That is not a valid email address')
        if length $email && $email !~ m/^[^\s\@]+\@[^\s\@]+\.[^\s\@]+$/;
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
    my $url = aconf('register_url');
    my $hook = length $url ? {
        url     => $url,
        secret  => aconf('register_secret'),
        timeout => aconf('register_timeout') || 10
    } : undef;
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

        # it didn't work out. it doesn't count toward the IP limit.
        if ($err || !$ok || account_exists($act_name)) {
            my $code = $err ? 'TEMPORARILY_UNAVAILABLE' :
                !$ok ? $code_or_hash : 'ACCOUNT_EXISTS';
            L("Registration of $act_name failed: $code".
                ($why ? " ($why)" : ''));
            my $times = $registered_by{$ip} || [];
            my ($i) = grep { $times->[$_] == $when } 0 .. $#$times;
            splice @$times, $i, 1 if defined $i;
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
            account => $act_name,
            hash    => $code_or_hash,
            email   => $info->{email},
            added   => time,
            changed => time
        );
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
        modes => [ 'service' ]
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
    my $reply = sub {
        $source->do_privmsgnotice(notice => $ns, clean_message(shift),
            force => 1);
    };
    my ($cmd, @args) = split ' ', $message // '';
    $cmd = uc($cmd // '');

    # only clients on this server; their connection is what registers.
    my $conn = $source->conn;
    if (!$conn && ($cmd eq 'REGISTER' || $cmd eq 'SET')) {
        return $reply->("Use \2$cmd\2 on ".$me->name);
    }

    # REGISTER <password> <email>, or [email] where it's optional
    my $usage = 'REGISTER <password> '.(email_required() ? '<email>' : '[email]');
    if ($cmd eq 'REGISTER') {
        my ($password, $email) = @args;
        return $reply->("Usage: \2$usage\2")
            if !length $password;
        my $act = $source->{nick};
        return register_account($conn, $act, $email, $password, sub {
            my ($code, $act, $msg) = @_;
            $reply->($code eq 'SUCCESS' ?
                "Account \2$act\2 registered. You are now logged in" :
                "Can't register \2$act\2: $msg");
        }, $reply);
    }

    # SET PASSWORD <password>
    if ($cmd eq 'SET' && uc($args[0] // '') eq 'PASSWORD') {
        my $password = $args[1];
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
            if (defined local_hash($act)) {
                $passwords->rows(account => $act)->update(
                    hash => $hash, changed => time
                );
            }
            else {
                $passwords->insert(account => $act, hash => $hash,
                    added => time, changed => time);
            }
            L("Local password for $act changed");
            $weak->do_privmsgnotice(notice => $ns,
                "The password for \2$act\2 has been changed",
                force => 1) if $weak;
        });
    }

    $reply->("\2$usage\2 registers an account named ".
        "for your nick and logs you in.");
    $reply->("\2SET PASSWORD <password>\2 sets your account's password. ".
        "You must be logged in.");
    $reply->("Clients can also use \2REGISTER\2 (draft/account-registration)".
        ", and \2CERTFP\2 to log in with a TLS certificate.");
}

$mod
