# Copyright (c) 2026, Mitchell Cooper
#
# Account.pm
#
# @name:            'Account'
# @package:         'M::Account'
# @description:     'built-in account services backed by an identity provider'
#
# @depends.bases+   'AddUser', 'UserCommands', 'UserNumerics'
# @depends.modules+ 'SASL'
#
# @author.name:     'Mitchell Cooper'
# @author.website:  'https://github.com/cooper'
#
# This module makes juno its own SASL agent. Accounts are not stored here;
# they live in an identity provider, so people use the same account and
# credentials everywhere and nobody keeps a separate IRC password. juno only
# checks credentials against it:
#
#   PLAIN         LDAP simple bind as the account (an application password)
#   OAUTHBEARER   OAuth 2.0 token introspection (RFC 7628, RFC 7662)
#   EXTERNAL      TLS client certificate fingerprints, added with CERTFP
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
use Scalar::Util qw(weaken);
use utils qw(conf broadcast);

our ($api, $mod, $pool, $conf, $me);

our (
    $agent,         # the SaslServ virtual user
    $worker,        # IO::Async::Function which talks to the identity provider
    $table,         # Evented::Database certfp table
    %mechanisms,    # mechanism name => { start, data }
    %sessions       # client UID => session hash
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

sub init {

    # certificate fingerprints for EXTERNAL.
    $table = $conf->table('account_certfps')                or return;
    $table->create_or_alter(@certfp_format);

    # the worker which talks to the identity provider. it runs in its own
    # process so a slow LDAP server or token endpoint never blocks the ircd.
    $worker = IO::Async::Function->new(
        code         => \&_worker,
        max_workers  => 2,
        idle_timeout => 60
    );
    $::loop->add($worker);

    # mechanisms, by what is configured.
    add_mechanisms();

    # the agent. it must exist before SASL looks for it.
    create_agent()                                          or return;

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

# true if a mechanism can be offered.
sub add_mechanisms {
    %mechanisms = ();

    # PLAIN needs an LDAP server and Net::LDAP.
    if (length aconf('ldap_url')) {
        if (eval { require Net::LDAP; 1 }) {
            $mechanisms{PLAIN} = {
                start => \&plain_start,
                data  => \&plain_data
            };
        }
        else {
            L('PLAIN is not offered because Net::LDAP is not installed');
        }
    }

    # OAUTHBEARER needs a token introspection endpoint.
    if (length aconf('oauth_introspect_url')) {
        $mechanisms{OAUTHBEARER} = {
            start => \&oauthbearer_start,
            data  => \&oauthbearer_data
        };
    }

    # EXTERNAL is on unless disabled.
    if (aconf('certfp') // 1) {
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

    # bind as the account.
    ask($s, ldap_bind => [ ldap_options(), $act_name, $password ], sub {
        my ($ok, $why) = @_;
        return $ok ? succeed($s, $act_name) : fail($s, $why);
    });
}

sub ldap_options {
    return {
        url     => aconf('ldap_url'),
        bind_dn => aconf('ldap_bind_dn') || 'name=%s',
        ca_file => aconf('ldap_ca_file'),
        verify  => aconf('ldap_verify') // 1,
        timeout => aconf('timeout') || 10
    };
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
    $name =~ s/\@.*$// if defined $name && (aconf('oauth_strip_realm') // 1);
    my $act_name = valid_account($name) or return 'no account in token';

    return 'token is for another account'
        if length $authz && lc $authz ne $act_name;
    return { account => $act_name };
}

##############
### WORKER ###
################################################################################

# ask the worker something. $then is called with its answer, unless the
# session has ended since.
sub ask {
    my ($s, $what, $args, $then) = @_;
    $s->{busy}++;
    $worker->call(args => [ $what, @$args ])->on_ready(sub {
        my $f = shift;
        delete $s->{busy};
        return if $s->{ended};
        if ($f->is_failed) {
            my ($err) = $f->failure;
            L("$what failed: $err");
            return fail($s, 'identity provider error');
        }
        $then->($f->get);
    })->retain;
}

# this runs in the worker process.
sub _worker {
    my $what = shift;
    return _ldap_bind(@_)  if $what eq 'ldap_bind';
    return _introspect(@_) if $what eq 'introspect';
    die "unknown request $what\n";
}

# returns (1) or (0, reason).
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
    return (0, 'LDAP: '.$res->error_name);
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

$mod
