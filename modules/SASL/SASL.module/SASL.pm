# Copyright (c) 2016, Mitchell Cooper
# Copyright (c) 2014, matthew
#
# Created on mattbook
# Thu Jun 26 22:26:14 EDT 2014
# SASL.pm
#
# @name:            'SASL'
# @package:         'M::SASL'
# @description:     'Provides SASL authentication'
#
# @depends.bases+   'Capabilities', 'RegistrationCommands', 'UserNumerics'
#
# @author.name:     'Matthew Barksdale'
# @author.website:  'https://github.com/mattwb65'
#
package M::SASL;

use warnings;
use strict;
use 5.010;

use MIME::Base64;
use Scalar::Util qw(weaken);
use Socket qw(AF_INET AF_INET6 inet_pton inet_ntop);
use utils qw(conf broadcast);

our ($api, $mod, $pool, $me);
our %failed;    # ip or account => { key => [ failures, time of the last ] }

our %user_numerics = (
    # Provided by Core: RPL_LOGGEDIN, RPL_LOGGEDOUT, RPL_NICKLOCKED
    RPL_SASLSUCCESS => [ 903, ':SASL authentication successful'             ],
    ERR_SASLFAIL    => [ 904, ':SASL authentication failed'                 ],
    ERR_SASLTOOLONG => [ 905, ':SASL message too long'                      ],
    ERR_SASLABORTED => [ 906, ':SASL authentication aborted'                ],
    ERR_SASLALREADY => [ 907, ':You have already authenticated using SASL'  ],
    RPL_SASLMECHS   => [ 908, '%s :are available SASL mechanisms'           ]
);

sub init {

    # sasl capability. its value is the list of mechanisms, once known,
    # without the ones this connection can't use.
    $mod->register_capability('sasl',
        sticky        => 1,
        manual_enable => 1,
        value         => $pool->{sasl_mechanisms},
        value_for     => \&mechanisms_for
    );

    # AUTHENTICATE command
    $mod->register_registration_command(
        name       => 'AUTHENTICATE',
        code       => \&rcmd_authenticate,
        after_reg  => 1,
        parameters => 1
    ) or return;

    # log the user in once registered
    $pool->on('user.initially_set_modes' =>
        \&on_user_set_modes, 'sasl.monitor');

    # protocol submodules
    $mod->add_companion_submodule('TS6::Base',  'TS6');
    $mod->add_companion_submodule('JELP::Base', 'JELP');

    # find saslserv to immediately enable the sasl capability
    # if it is present now
    find_saslserv();

    return 1;
}

sub is_valid_agent {
    my $agent = shift;
    return if !$agent || !$agent->is_mode('service');
    return $agent;
}

my $have_saslserv;
sub find_saslserv {
    my $saslserv = conf('services', 'saslserv') or return;
    $saslserv = $pool->lookup_user_nick($saslserv);
    undef $saslserv if !is_valid_agent($saslserv);

    # we can't find the agent, so start looking for it.
    if (!$saslserv) {
        undef $have_saslserv;
        D('Watching for SASL agent');
    }

    # we found the agent.
    if (!$have_saslserv && $saslserv) {
        $have_saslserv++;

        # watch SaslServ in case it disappears
        weaken(my $weak_mod = $mod);
        $saslserv->on(quit => sub {
            my ($saslserv) = @_;
            $weak_mod or return;

            # disable it and start monitoring again. forget the mechanisms,
            # since whatever replaces SaslServ might offer different ones.
            $weak_mod->disable_capability('sasl');
            set_mechanisms(undef);
            D('Lost SaslServ');
            undef $have_saslserv;

        }, 'saslserv.monitor');

        # enable the capability for now
        $mod->enable_capability('sasl');
        D('Found SASL agent');
    }

    return $saslserv;
}

# the mechanisms offered by services, as a comma-separated list, or undef if
# no list has been received.
sub mechanisms { $pool->{sasl_mechanisms} }

# set the mechanisms offered by services. returns the normalized list.
# this becomes the value of the sasl capability, so clients with cap-notify
# are sent CAP NEW if it has changed.
sub set_mechanisms {
    my $list = shift // '';
    my %seen;
    my @mechs = grep { length && !$seen{$_}++ }
        map { uc } split /[,\s]+/, $list;
    $list = @mechs ? join(',', @mechs) : undef;
    return $list if ($list // '') eq ($pool->{sasl_mechanisms} // '');

    $pool->{sasl_mechanisms} = $list;
    $mod->set_capability_value(sasl => $list);
    D('SASL mechanisms: '.($list // 'unknown'));
    return $list;
}

# true if services offer this mechanism, or if we don't know what they offer
sub mechanism_ok {
    my $mech = uc shift;
    my $list = mechanisms() or return 1;
    return scalar grep { $_ eq $mech } split /,/, $list;
}

# PLAIN sends the password itself, so it's only for TLS connections unless
# saslserv_plain_tls_only is off.
sub plain_ok {
    my $conn = shift;
    return $conn->{ssl} || !conf('services', 'saslserv_plain_tls_only');
}

# the mechanisms a connection may use, or undef if we don't know.
sub mechanisms_for {
    my ($conn, $list) = @_;
    $list //= mechanisms();
    return $list if !defined $list || plain_ok($conn);
    return join ',', grep { $_ ne 'PLAIN' } split /,/, $list;
}

# Registration command: AUTHENTICATE
sub rcmd_authenticate {
    my ($conn, $event, $arg) = @_;

    # if the connection does not have the sasl capability, drop the message.
    return if !$conn->has_cap('sasl');

    # already authenticated successfully, so this is a reauthentication
    if ($conn->{sasl_complete}) {
        if (!conf('services', 'saslserv_allow_reauthentication')) {
            $conn->numeric('ERR_SASLALREADY');
            return;
        }
        delete $conn->{sasl_complete};
        delete $conn->{sasl_agent};
    }

    # if the arg is >400, do not process.
    if (length $arg > 400) {
        $conn->numeric('ERR_SASLTOOLONG');
        return;
    }

    # aborted!
    if ($arg eq '*') {
        abort_sasl($conn);
        return;
    }

    # SaslServ not found
    my $saslserv = find_saslserv();
    if (!$saslserv) {
        abort_sasl($conn);
        return;
    }

    # find this connection's SASL agent server. sasl_agent is stored only after
    # the SASL S request has been sent to the SASL agent.
    my $agent = is_valid_agent($pool->lookup_user($conn->{sasl_agent}));

    # no agent, so this starts an exchange and $arg is the mechanism.
    if (!$agent) {

        # PLAIN without TLS. tell the client what it can use instead.
        if (uc $arg eq 'PLAIN' && !plain_ok($conn)) {
            my $list = mechanisms_for($conn);
            $conn->numeric(RPL_SASLMECHS => $list) if length $list;
            $conn->numeric('ERR_SASLFAIL');
            return;
        }

        # too many failures from this address lately. this doesn't count
        # toward the address's failures, but it does toward the connection's.
        if (my $wait = failure_wait(ip => ip_key($conn->{ip}))) {
            $conn->server_notice(SASL => 'Too many failed logins from your '.
                "address. Try again in $wait seconds");
            $conn->numeric('ERR_SASLFAIL');
            $conn->{sasl_failures}++;
            check_failures($conn, 1);
            return;
        }
    }

    # allocate a UID if we haven't already.
    if (!length $conn->{uid}) {
        my $uid = $conn->{uid} = $me->{sid}.$pool->{user_i}++;
        $pool->reserve_uid($uid, $conn);
    }

    # the agent is our own (the Account module provides built-in services),
    # so there is nothing to forward.
    if ($saslserv->{account_agent}) {
        return M::Account::local_authenticate($conn, $arg);
    }

    # this client has no agent.
    # send out SASL S and SASL H.
    if (!$agent) {

        # services don't offer this mechanism. tell the client which ones
        # they do, without bothering services.
        if (!mechanism_ok($arg)) {
            $conn->numeric(RPL_SASLMECHS => mechanisms());
            $conn->numeric('ERR_SASLFAIL');
            return;
        }

        # shared between SASL S and SASL H.
        my @common = (
            $me,                        # source server
            $saslserv->server->name,    # server mask target
            $conn->{uid},         # the connection's temporary UID
            $saslserv->{uid},           # UID of SASL service
        );

        # send SASL H.
        $saslserv->forward(sasl_host_info =>
            @common,                    # common parameters
            $conn->{host},        # connection host
            $conn->{ip}           # connection IP address
        );

        # send SASL S.
        $saslserv->forward(sasl_initiate =>
            @common,                    # common parameters
            $arg,                       # authentication method; e.g. PLAIN
            $conn->{certfp}             # TLS client cert fingerprint or undef
        );

        # store the SASL agent.
        $conn->{sasl_agent} = $saslserv->id;

    }

    # the client has an agent. forward this as client data to the agent.
    elsif (length $arg) {
        $agent->forward(sasl_client_data =>
            $me,                        # source server
            $agent->server->name,       # server mask target
            $conn->{uid},         # the connection's temporary UID
            $agent->{uid},              # UID of SASL service
            $arg                        # base64 encoded client data
        );
    }

    # not sure what to do with this.
    else {
        abort_sasl($conn);
        return;
    }

    return 1;
}

# the client has aborted authentication
sub abort_sasl {
    my $conn = shift;
    return if $conn->{sasl_complete};

    # tell the user it's over.
    $conn->numeric('ERR_SASLABORTED');

    # find the SASL agent. if no SASL agent is set, that's fine.
    # that means abort_sasl() was called before even determining it.
    my $agent = $pool->lookup_user($conn->{sasl_agent}) or return;

    # our own agent. just forget the exchange.
    if ($agent->{account_agent}) {
        return M::Account::local_abort($conn);
    }

    # tell the agent that the user aborted the exchange.
    $agent->forward(sasl_done =>
        $me,                        # source server
        $agent->server->name,       # server mask target
        $conn->{uid},         # the connection's temporary UID
        $agent->{uid},              # UID of SASL service
        'A'                         # for abort
    );
}

# update user mask. * = unchanged
sub update_user_info {
    my ($source, $conn, $nick, $ident, $cloak, $act_name) = @_;
    my $user = $conn->user;
    my $nick_ts = time;

    # which things are we updating?
    my $update_nick  = length $nick  && utils::validnick($nick, 1);
    my $update_ident = length $ident && utils::validident($ident);
    my $update_cloak = length $cloak && 1; # TODO: (#157) validhost()

    # updating nick. we may have to deal with a collision.
    if ($update_nick) {

        # look for an existing user/conn by this nick.
        my $existing = $pool->nick_in_use($nick);
        my $is_the_user = $existing && $user && $user == $existing;
        my $is_the_conn = $existing && $conn == $existing;

        # unless the nick belongs to the existing user, we have to kill it.
        if ($existing && !$is_the_user && !$is_the_conn) {

            # for connections, just drop them.
            if ($existing->isa('connection')) {
                $existing->done('Overriden');
            }

            # for users, kill locally or remotely.
            else {
                my $reason = 'Nickname regained by services';
                $existing->get_killed_by($me, $reason);
                broadcast(kill => $me, $existing, $reason);
            }
        }
    }

    # registered user.
    # each protocol implementation will send out some command to notify
    # servers that the existing user's fields have changed.
    if ($user) {
        if ($update_nick) {
            $user->do_nick_local($nick, $nick_ts);
        }
        if ($update_ident || $update_cloak) {
            $user->get_mask_changed(
                $update_ident ? $ident : $user->{ident},    # ident
                $update_cloak ? $cloak : $user->{cloak},    # cloak
                $source->name                               # setby
            );
        }
        broadcast(signon =>
            $user,                                          # user
            $update_nick  ? $nick    : $user->{nick},       # new nick
            $update_ident ? $ident   : $user->{ident},      # new ident
            $update_cloak ? $cloak   : $user->{cloak},      # new cloak
            $update_nick  ? $nick_ts : $user->{nick_time},  # new nick TS
            $act_name                               # new account name or undef
        );
    }

    # non-registered connection.
    # we don't need to send anything out because (E)UID has not been sent yet.
    else {
        $conn->{nick}  = $nick  if $update_nick;
        $conn->{ident} = $ident if $update_ident;
        $conn->{cloak} = $cloak if $update_cloak;
    }

    return update_account($conn, $user, $act_name);
}

# update the account name. none = logout
sub update_account {
    my ($conn, $user, $act_name) = @_;
    if ($act_name) { $conn->{sasl_account} = $act_name }
    else           { delete $conn->{sasl_account}     }

    # a registered user reauthenticated. if the account changed, it's like any
    # other login or logout, so users with account-notify are told.
    my $old = $user && $user->{account} ? $user->{account}{name} : '';
    if ($user && ($act_name // '') ne $old) {
        return $act_name ?
            $user->do_login_local($act_name) :
            $user->do_logout_local;
    }

    # otherwise, just tell the user.
    my $mask = $user ? $user->full :
        $conn->{nick}.'!'.$conn->{ident}.'@'.($conn->{cloak} // $conn->{host});
    $conn->numeric($act_name ?
        (RPL_LOGGEDIN  => $mask, $act_name, $act_name) :
        (RPL_LOGGEDOUT => $mask)
    );
    return 1;
}

# a local connection's exchange failed, and $conn->{sasl_failures} has been
# counted. it counts against the address too, unless $not_ip. returns false if
# the connection has had too many and is dropped.
sub check_failures {
    my ($conn, $not_ip) = @_;
    add_failure(ip => ip_key($conn->{ip})) unless $not_ip;
    my $max = conf('services', 'saslserv_max_failures');
    return 1 if $conn->{sasl_failures} <= $max;
    $conn->done('Too many SASL authentication failures');
    return;
}

################
### FAILURES ###
################################################################################
#
# Failures are also counted across connections: for each address, on the
# client's server, and for each account, by our own agent (the Account module),
# which knows the account a password was for. After saslserv_ip_failures or
# saslserv_account_failures of them, the next try has to wait saslserv_backoff
# seconds, and each failure after that doubles it, up to saslserv_backoff_max.
# Failures are forgotten once there's been none for saslserv_backoff_max
# seconds past the wait.
#

# the key for an address. IPv6 addresses count by /64, since a host usually
# has a whole one to itself.
sub ip_key {
    my $ip = shift // return;
    return $ip if index($ip, ':') == -1;
    my $addr = inet_pton(AF_INET6, $ip) // return $ip;
    return inet_ntop(AF_INET, substr $addr, 12)         # IPv4-mapped
        if substr($addr, 0, 12) eq ("\0" x 10)."\xff\xff";
    return inet_ntop(AF_INET6, substr($addr, 0, 8)."\0" x 8).'/64';
}

# seconds until $kind ('ip' or 'account') $key may try again; 0 if now.
sub failure_wait {
    my ($kind, $key) = @_;
    my $f = defined $key && $failed{$kind}{$key} or return 0;
    my $max     = conf('services', "saslserv_${kind}_failures");
    my $first   = conf('services', 'saslserv_backoff')     || 60;
    my $longest = conf('services', 'saslserv_backoff_max') || 3600;

    # how long the wait is after this many failures.
    my $wait = 0;
    if ($max && $f->[0] >= $max) {
        $wait = $first * 2 ** ($f->[0] - $max);
        $wait = $longest if $wait > $longest;
    }

    # forget them once they're old enough.
    my $left = int($f->[1] + $wait - time);
    if ($left + $longest <= 0) {
        delete $failed{$kind}{$key};
        return 0;
    }
    return $left > 0 ? $left : 0;
}

# count a failure for $kind $key.
sub add_failure {
    my ($kind, $key) = @_;
    return if !defined $key;
    prune_failures();
    failure_wait($kind, $key);          # forget the old ones first
    my $f = $failed{$kind}{$key} ||= [ 0, 0 ];
    $f->[0]++;
    $f->[1] = time;
}

# forget the failures for $kind $key, as when the account logs in.
sub clear_failures {
    my ($kind, $key) = @_;
    delete $failed{$kind}{$key} if defined $key;
}

# now and then, forget old failures nobody has come back to.
my $last_prune = 0;
sub prune_failures {
    return if time - $last_prune < 60;
    $last_prune = time;
    foreach my $kind (keys %failed) {
        failure_wait($kind, $_) for keys %{ $failed{$kind} };
    }
}

# we've already sent RPL_LOGGEDIN at this point.
sub on_user_set_modes {
    my ($user, $event) = @_;

    # if we're looking for the SASL agent, this might be it
    if (!$have_saslserv && is_valid_agent($user)) {
        find_saslserv();
    }

    # this might be a local user which is now ready to login
    $user->is_local or return;
    my $act_name = delete $user->{sasl_account} or return;
    D("SASL login $$user{nick} as $act_name");
    $user->do_login_local($act_name, 1); # the 1 means no RPL_LOGGED*
}

$mod
