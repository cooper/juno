# Copyright (c) 2009-17, Mitchell Cooper
#
# @name:            "ircd::user"
# @package:         "user"
# @description:     "represents an IRC user"
# @version:         ircd->VERSION
#
# @no_bless
# @preserve_sym
#
# @author.name:     "Mitchell Cooper"
# @author.website:  "https://github.com/cooper"
#
package user;

use warnings;
use strict;
use 5.010;
use parent 'Evented::Object';
use overload
    fallback => 1,
    '""'     => sub { shift->id },
    '0+'     => sub { shift     },
    bool     => sub { 1         };

use List::Util   'first';
use Scalar::Util 'blessed';
use utils qw(
    v notice col conf irc_time cut_to_limit irc_lc
    simplify ref_to_list broadcast match
);

our ($api, $mod, $pool, $me, $conf);

#########################
### LOW-LEVEL METHODS ###
################################################################################

# create a new user.
sub new {
    my ($class, %opts) = @_;
    return bless {
        modes       => [],
        flags       => [],
        nick_time   => time,
        time        => time,
        cloak       => $opts{host},
        %opts
    }, $class;
}

#=============#
#=== Modes ===#
#=============#

# user has a mode enabled.
sub is_mode {
    my ($user, $mode) = @_;
    return 1 if defined first { $_ eq $mode } @{ $user->{modes} };
    return;
}

# low-level setting of mode.
sub set_mode {
    my ($user, $name) = @_;
    return if $user->is_mode($name);
    D("$$user{nick} +$name");
    push @{ $user->{modes} }, $name;
}

# low-level unsetting of mode.
sub unset_mode {
    my ($user, $name) = @_;

    # is the user set to this mode?
    if (!$user->is_mode($name)) {
        D("attempted to set -$name on $$user{nick}, but it wasn't set");
        return;
    }

    # he is, so remove it.
    D("$$user{nick} -$name");
    @{ $user->{modes} } = grep { $_ ne $name } @{ $user->{modes} };

    return 1;
}

# handle a mode string and convert the mode letters to their mode
# names by searching the user's server's modes. returns the mode
# string, or '+' if no changes were made.
sub handle_mode_string {
    my ($user, $mode_str, $force) = @_;
    D("$$user{nick} $mode_str");
    my $state = 1;
    my $str   = '+';
    letter: foreach my $letter (split //, $mode_str) {
        if ($letter eq '+') {
            $str .= '+' unless $state;
            $state = 1;
        }
        elsif ($letter eq '-') {
            $str .= '-' if $state;
            $state = 0;
        }
        else {
            my $name = $user->{server}->umode_name($letter);
            if (!defined $name) {
                notice(user_mode_unknown =>
                    ($state ? '+' : '-').$letter,
                    $user->{server}{name}, $user->{server}{sid}
                ) unless $user->{server}{told_missing_umode}{$letter}++;
                next;
            }

            # ignore stupid mode changes.
            if ($state && $user->is_mode($name) ||
              !$state && !$user->is_mode($name)) {
                next;
            }

            # don't allow this mode to be changed if the test fails
            # *unless* force is provided. generally ou want to use
            # tests only is local, since servers can do whatever.
            my $win = $pool->fire_user_mode($user, $state, $name);
            next if !$win && !$force;

            # do the change.
            my $do = $state ? 'set_mode' : 'unset_mode';
            $user->$do($name);
            $str .= $letter;

        }
    }

    # it's easier to do this than it is to
    # keep track of them
    # FIXME: (#158) PLEASE!
    $str =~ s/\+\+/\+/g;
    $str =~ s/\-\-/\-/g;
    $str =~ s/\+\-/\-/g;
    $str =~ s/\-\+/\+/g;

    return '' if $str eq '+' || $str eq '-';
    return $str;
}

# returns a +modes string.
sub mode_string {
    my $user   = shift;
    my $server = shift || $user->{server};
    return '+'.join('', sort map {
        $server->umode_letter($_) // ''
    } @{ $user->{modes} });
}

#=============#
#=== Flags ===#
#=============#

*flags          = \&connection::flags;
*has_flag       = \&connection::has_flag;
*add_flags      = \&connection::add_flags;
*remove_flags   = \&connection::remove_flags;
*clear_flags    = \&connection::clear_flags;

# after a flag change, set and +/-ircop as needed
# and notify opers
sub update_flags {
    my $user = shift;
    my $their_flags = $user->{flags};

    # our user. we may set +/-o if necessary
    if ($user->is_local) {

        # make the user an IRCop
        my $is_ircop = $user->is_mode('ircop');
        my $mode = $user->{server}->umode_letter('ircop');
        if (!$is_ircop && @$their_flags) {
            $user->do_mode_string("+$mode", 1);
            $user->numeric('RPL_YOUREOPER');
        }

        # revoke the user of IRCop. with no flags left, there is nothing
        # more to tell them; server notices only go to IRCops.
        elsif ($is_ircop && !@$their_flags) {
            $user->do_mode_string("-$mode", 1);
            return;
        }

        # notify flags and notices
        $user->server_notice("You now have flags: @$their_flags")
            if @$their_flags;
        my @all_notices = @{ $user->{notice_flags} || [] };
        my $noti = scalar @all_notices; my $s = $noti == 1 ? '' : 's';
        $user->server_notice("You are now subscribed to $noti server notice$s")
            if $noti;
    }

    notice(user_opered =>
        $user->notice_info,
        $user->{server}{name},
        "@$their_flags"
    ) if @$their_flags;
}

# has a notice flag
sub has_notice {
    my ($user, $flag) = (shift, lc shift);
    return unless $user->{notice_flags};
    foreach my $f (@{ $user->{notice_flags} }) {
        return 1 if $f eq 'all';
        return 1 if $f eq $flag;
    }

    return;
}

# add a notice flag
sub add_notices {
    my ($user, @flags) = (shift, map { lc } @_);
    foreach my $flag (@flags) {
        next if $user->has_notice($flag);
        push @{ $user->{notice_flags} ||= [] }, $flag;
    }
}

# ->do_oper($oper_name)
#
# opers a local user with an oper block, as a successful OPER does: the flags
# and notices of the block and its class are added, and other servers are told.
# checking the password and hosts is up to the caller.
#
sub do_oper {
    &_check_local or return;
    my ($user, $oper_name) = @_;
    my %oper = $conf->hash_of_block([ 'oper', $oper_name ]);

    # whatever opers the user now, it's not only an account (see below).
    delete $user->{oper_account};

    # flags in their own oper block.
    my @privs = ref_to_list($oper{flags});
    my @notis = ref_to_list($oper{notices});

    # flags from oper class
    push @privs, connection::class_flags($oper{class}, 'priv');
    push @notis, connection::class_flags($oper{class}, 'noti');

    # add the flags
    @privs = $user->add_flags(@privs);
    $user->add_notices(@notis);
    $user->update_flags;

    # no privileges and no notices
    $user->numeric("Oper '$oper_name' has no privileges")
        if !@privs && !@notis;

    # the last-opered-as name.
    # this should NOT be used to check if a user is an IRCop.
    $user->{oper} = $oper_name;

    # tell other servers
    broadcast(oper => $user, @privs) if @privs;

    return 1;
}

# ->oper_by_account()
#
# opers a local user who is logged in to an account listed in an oper block's
# account option, if the user matches the block's hosts. account names compare
# case-insensitively. if several blocks qualify, the first by name is used.
#
# returns the oper name, or nothing if the user wasn't opered.
#
sub oper_by_account {
    &_check_local or return;
    my $user = shift;
    my $act_name = $user->{account} ? lc $user->{account}{name} : return;

    foreach my $oper_name (sort $conf->names_of_block('oper')) {
        my %oper = $conf->hash_of_block([ 'oper', $oper_name ]);

        # the account must be listed.
        next unless first { lc $_ eq $act_name } ref_to_list($oper{account});

        # oper is limited to specific host(s).
        if (defined $oper{host}) {
            my @hosts = ref_to_list($oper{host});
            next unless first { match($user, $_) } @hosts;
        }

        $user->do_oper($oper_name) or return;
        $user->{oper_account} = $act_name;
        notice(user_opered_account =>
            $user->notice_info, $oper_name, $user->{account}{name});
        return $oper_name;
    }

    return;
}

#===============#
#=== Actions ===#
#===============#

# low-level nick change
#
# returns new nick time on success.
# succeeds when the nick was the same as before.
#
sub change_nick {
    my ($user, $new_nick, $new_time) = @_;
    my ($old_nick, $old_time) = @$user{ qw(nick nick_time) };
    $new_time ||= time;

    # update the user table. this can fail if taken or invalid
    $pool->change_user_nick($user, $new_nick) or return;
    my @event_args = ($old_nick, $new_nick, $old_time, $new_time);
    $user->fire(will_change_nick => @event_args);

    # get notice info before changing
    my @notice_info = $user->notice_info;

    # do the change
    $user->{nick}      = $new_nick;
    $user->{nick_time} = $new_time;

    $user->fire(change_nick => @event_args);
    notice(user_nick_change => @notice_info, $new_nick);
    return $new_time;
}

# set away msg.
sub set_away {
    my ($user, $reason) = @_;
    $user->{away} = $reason;
    D("$$user{nick} is now away: $reason");
}

# return from away.
sub unset_away {
    my $user = shift;
    return if !defined $user->{away};
    D("$$user{nick} returned from away: $$user{away}");
    delete $user->{away};
}

# user::away_reason_for($reason, $to)
#
# an away reason as it is shown to the user $to. 'AWAY *' means not present
# for no particular reason (IRCv3 draft/pre-away); users without that
# capability, including remote ones, see something readable instead.
#
sub away_reason_for {
    my ($reason, $to) = @_;
    return $reason if $reason ne '*' || $to->has_cap('draft/pre-away');
    return 'Not present';
}

# handle a user quit.
# this does not close a connection; use $user->conn->done() for that.
sub quit {
    my ($user, $reason, $quiet, $batch) = @_;
    $user->fire(will_quit => $reason, $quiet);
    notice(user_quit =>
        $user->notice_info, $user->{real}, $user->{server}{name}, $reason)
        unless $quiet;

    # send to all users in common channels as well as himself
    $user->send_to_channels("QUIT :$reason", batch => $batch);
    
    # remove from all channels.
    $_->remove($user) foreach $user->channels;

    # remove from pool.
    $pool->delete_user($user) if $user->{pool};

    $user->fire(quit => $reason, $quiet);
    $user->delete_all_events();
}

#==================#
#=== Properties ===#
#==================#

# channels. I need to make this more efficient eventually.
sub channels {
    my ($user, @channels) = shift;
    foreach my $channel ($pool->channels) {
        next unless $channel->has_user($user);
        push @channels, $channel;
    }
    return @channels;
}

# user is a member of this server.
sub is_local { shift->{server} == $me }

# full visible mask, e.g. w/ cloak.
sub full {
    my $user = shift;
    "$$user{nick}!$$user{ident}\@$$user{cloak}"
}

# full actual mask.
sub fullreal {
    my $user = shift;
    "$$user{nick}!$$user{ident}\@$$user{host}"
}

# full mask w/ IP rather than host.
sub fullip {
    my $user = shift;
    "$$user{nick}!$$user{ident}\@$$user{ip}"
}

# convenience for passing info to notice().
sub notice_info {
    my $user = shift;
    return "$$user{nick} ($$user{ident}\@$$user{host})";
}

# hops to another server or user.
sub hops_to {
    my ($server1, $target) = (shift->{server}, shift);
    my $server2 = $target->{server} || $target;
    return $server1->hops_to($server2);
}

sub id            { shift->{uid}      }
sub name          { shift->{nick}     }
sub server        { shift->{server}   }
sub location      { shift->{location} }
sub user          { shift             }

##########################
### HIGH-LEVEL METHODS ###
################################################################################

# a notice from server.
# revision: supports nonlocal users as well now.
sub server_notice {
    my ($user, @args) = @_;

    # first parameter can be a server
    my $server = $me;
    if (blessed $args[0] && $args[0]->isa('server')) {
        $server = shift @args;
    }

    my $cmd = ucfirst $args[0];
    my $msg = defined $args[1] ? "*** \2$cmd:\2 $args[1]" : $args[0];

    # user is local.
    if ($user->is_local) {
        $user->sendfrom($server->full, "NOTICE $$user{nick} :$msg");
        return 1;
    }

    # not local; pass it on.
    $user->forward(privmsgnotice => 'NOTICE', $server, $user, $msg);

}

# send a numeric to a local or remote user.
sub numeric {
    my ($user, $const, @response) = (shift, shift);

    # does not exist.
    if (!$pool->numeric($const)) {
        L("attempted to send nonexistent numeric $const");
        return;
    }

    my ($num, $val) = @{ $pool->numeric($const) };

    # CODE reference for numeric response.
    if (ref $val eq 'CODE') {
        @response = $val->($user, @_);
    }

    # formatted string.
    else {
        @response = sprintf $val, @_;
    }

    # local user.
    if ($user->is_local) {
        $user->sendme("$num $$user{nick} $_") foreach @response;
    }

    # remote user.
    else {
        $user->forward(num => $me, $user, $num, $_)
            foreach @response;
    }

    return 1;

}

sub simulate_numeric {
    my ($user, $const, @response) = (shift, shift);

    # does not exist.
    if (!$pool->numeric($const)) {
        L("attempted to emulate nonexistent numeric $const");
        return;
    }

    my ($num, $val) = @{ $pool->numeric($const) };
    my $prefix = ":$$me{name} $num $$user{nick} ";

    # CODE reference for numeric response.
    if (ref $val eq 'CODE') {
        @response = map $prefix.$_, $val->($user, @_);
    }

    # formatted string.
    else {
        @response = $prefix.sprintf($val, @_);
    }

    return wantarray ? @response : $response[0];
}

# handle incoming data or emulate it.
# these work both locally and remotely.
# see ->handle() and ->handle_with_opts() for local-only versions.
sub handle_unsafe           { _handle_with_opts(1,     @_[0,1]) }
sub handle_with_opts_unsafe { _handle_with_opts(1,     @_)      }

# handle a kill on a local or remote user.
# does NOT propgate.
sub get_killed_by {
    my ($user, $source, $reason) = @_;

    # if the reason is not passed as a ref, add the name.
    if (!ref $reason) {
        my $name = $source->name;
        $reason = \ "$name ($reason)";
    }

    # local user with conn still active, use ->done().
    if ($user->conn) {
        $user->conn->{killed} = 1;
        $user->sendfrom($source->full, "KILL $$user{nick} :$$reason");
        $user->conn->done("Killed ($$reason)");
    }

    # remote user, use ->quit().
    else {
        $user->quit("Killed ($$reason)");
    }

    notice(user_killed => $user->notice_info, $source->full, $$reason);
    return 1;
}

# handle a ident or cloak change.
#
# sends notifications to local users,
# but any user (local or nonlocal) can be passed.
#
sub get_mask_changed {
    my ($user, $new_ident, $new_host, $set_by) = @_;
    my $old_ident = $user->{ident};
    my $old_host  = $user->{cloak};

    # nothing has changed.
    return if $old_host eq $new_host && $old_ident eq $new_ident;

    # tell the user his host has changed.
    # only do so if welcoming is done because otherwise it's postponed.
    if ($new_host ne $old_host && $user->is_local && $user->{init_complete}) {

        # new host might have a set by
        if ($new_host ne $user->{host}) {
            $user->numeric(length $set_by ?
                (RPL_HOSTHIDDEN_SVS => $new_host, $set_by) :
                (RPL_HOSTHIDDEN     => $new_host)
            );
        }

        # reset to real host
        else {
            $user->numeric(RPL_HOSTHIDDEN_RST => $new_host);
        }
    }

    # send CHGHOST to those who support it, including the user.
    my %sent_chghost = %{ $user->send_to_channels(
        "CHGHOST $new_ident $new_host",
        cap     => 'chghost',
        monitor => 1
    ) };

    # don't tell the user that he has quit.
    $sent_chghost{$user}++;

    # for clients not supporting CHGHOST, we have to emulate a reconnect,
    # unless this was explicitly disabled.
    my $new_full = "$$user{nick}!$new_ident\@$new_host";
    my %tags     = $user->message_tags;
    my $quit_msg = message->new(
        source  => $user->full,
        command => 'QUIT',
        params  => [ 'Changing host' ],
        tags    => \%tags
    );
    my %sent_quit; # only send QUIT once, but send JOIN/MODE for each chan
    foreach my $channel (conf('users', 'chghost_quit') ? $user->channels : ()) {

        # determine status mode letters, if any.
        my @levels = $channel->user_get_levels($user); # already sorted
        my $letters = join '',
            map { $ircd::channel_mode_prefixes{$_}[0] } @levels;
        $letters .= join(' ', '', ($user->name) x length $letters);

        # send commands to users we didn't already do above.
        foreach my $usr ($channel->users) {

            # not local user or already sent CHGHOST
            next if !$usr->is_local;
            next if $sent_chghost{$usr};

            # QUIT and JOIN.
            #
            # consider: things like extended-join, away-notify are not dealt
            # with here. we're pretty much assuming that if a client has those
            # capabilities, it should also have chghost...
            #
            $usr->send($quit_msg) unless $sent_quit{$usr};
            $usr->send(message->new(
                source  => $new_full,
                command => 'JOIN',
                params  => [ $channel->name ],
                tags    => \%tags
            ));

            # MODE for statuses.
            $usr->sendfrom($me->full, "MODE $$channel{name} +$letters")
                if length $letters;

            $sent_quit{$usr}++;
        }
    }

    # set the stuff.
    $user->{ident} = $new_ident;
    $user->{cloak} = $new_host;

    notice(user_mask_change => $user->name,
        $old_ident, $old_host, $new_ident, $new_host)
        if !$user->is_local || $user->{init_complete};
    return 1;
}

# locally handle a user save.
# despite the name, this works for remote users.
sub save_locally {
    my $user = shift;
    my $uid  = $user->{uid};
    my $old_nick = $user->name;

    # notify the user, tell his buddies, and change his nick.
    $user->numeric(RPL_SAVENICK => $uid) if $user->is_local;
    $user->do_nick_local($uid, 100);

    notice(user_saved => $user->notice_info, $old_nick);
    return 1;
}

# ->do_away()
# ->do_away_local()
#
# handles and sets an AWAY locally for both local and remote users.
#
# to unset, $reason should be undef or ''
#
# returns
#   nothing (failed),
#   1 (set away successfully),
#   2 (unset away successfully)
#

sub do_away {
    my ($user, $reason) = (shift, @_);
    my $ret = $user->do_away_local(@_) or return;
    broadcast(away => $user)        if $ret == 1;
    broadcast(return_away => $user) if $ret == 2;
    return $ret;
}

sub do_away_local {
    my ($user, $reason) = @_;

    # setting
    if (length $reason) {

        # truncate it to our local limit.
        my $reason = cut_to_limit('away', $reason);

        # set away, tell the user if he's local.
        $user->set_away($reason);
        $user->numeric('RPL_NOWAWAY') if $user->is_local;

        # let people with away-notify know he's away.
        $user->send_to_channels(
            sub { 'AWAY :'.away_reason_for($reason, shift) },
            cap     => 'away-notify',
            no_self => 1,
            monitor => 1
        );

        return 1; # means set
    }

    # unsetting
    return unless length $user->{away};

    # unset away, tell the user if he's local.
    $user->unset_away;
    $user->numeric('RPL_UNAWAY') if $user->is_local;

    # let people with away-notify know he's back.
    $user->send_to_channels('AWAY',
        cap     => 'away-notify',
        no_self => 1,
        monitor => 1
    );

    return 2; # means unset
}

sub do_part_all {
    my $user = shift;
    my $ret = $user->do_part_all_local(@_);
    broadcast(part_all => $user);
    return $ret;
}

# handles a JOIN 0 or like locally for both local and remote users.
sub do_part_all_local {
    my $user = shift;
    my @channels = $user->channels;
    $_->do_part_local($user, undef, 1) foreach @channels;
    notice(user_part_all =>
        $user->notice_info, join(' ', map $_->{name}, @channels));
    return 1;
}

# note that this uses su_login
sub do_login {
    my ($user, $act_name) = (shift, @_);
    my $ret = $user->do_login_local(@_) or return;
    broadcast(su_login => $me, $user, $act_name);
    return $ret;
}

# handles an account login locally for both local and remote users.
sub do_login_local {
    my ($user, $act_name, $no_num) = @_;

    # tell users with account-notify, including the user.
    # this comes first so that its account tag is the previous account.
    $user->send_to_channels("ACCOUNT $act_name",
        cap     => 'account-notify',
        monitor => 1
    );
    $user->{account} = { name => $act_name };

    # tell this user
    $user->numeric(RPL_LOGGEDIN => $user->full, $act_name, $act_name)
        if $user->is_local && !$no_num;

    notice(user_logged_in => $user->notice_info, $act_name);

    # the account may make a local user an oper. one still registering is
    # opered once it has been welcomed.
    $user->oper_by_account if $user->is_local && $user->{init_complete};

    return 1;
}

# note that this uses su_logout
sub do_logout {
    my $user = shift;
    my $ret = $user->do_logout_local(@_) or return;
    broadcast(su_logout => $me, $user);
    return $ret;
}

# handles an account logout locally for both local and remote users.
sub do_logout_local {
    my ($user, $no_num) = @_;
    my $old = $user->{account} or return;

    # tell users with account-notify, including the user.
    # this comes first so that its account tag is the previous account.
    $user->send_to_channels('ACCOUNT *',
        cap     => 'account-notify',
        monitor => 1
    );
    delete $user->{account};

    # tell this user
    $user->numeric(RPL_LOGGEDOUT => $user->full)
        if $user->is_local && !$no_num;

    notice(user_logged_out => $user->notice_info, $old->{name});

    # a local user opered by this account isn't an oper without it. (that's
    # being logged out, which services do when an account is deleted;
    # switching to another account doesn't deoper.)
    if ($user->is_local && $user->{oper_account} &&
      lc $user->{oper_account} eq lc $old->{name}) {
        delete $user->{oper_account};
        my $mode = $user->{server}->umode_letter('ircop');
        $user->do_mode_string("-$mode", 1) if $user->is_mode('ircop');
    }

    return 1;
}

# ->do_setname()
# ->do_setname_local()
#
# changes the realname of a local or remote user. local users with the setname
# capability who share a channel with the user are notified, as is the user.
#
# returns true if the realname changed.
#
sub do_setname {
    my ($user, $new_real) = @_;
    $user->do_setname_local($new_real) or return;
    broadcast(setname => $user, $new_real);
    return 1;
}

sub do_setname_local {
    my ($user, $new_real) = @_;
    return if !length $new_real || $new_real eq $user->{real};
    $user->{real} = $new_real;
    $user->send_to_channels("SETNAME :$new_real",
        cap     => 'setname',
        monitor => 1
    );
    return 1;
}

# returns new nick TS on success, false otherwise.
# note that this succeeds if the nick is the same as it was already
sub do_nick {
    my $user = shift;
    my $ret = $user->do_nick_local(@_);
    broadcast(nick_change => $user) if $ret;
    return $ret;
}

# returns new nick TS on success, false otherwise.
# note that this succeeds if the nick is the same as it was already
sub do_nick_local {
    my ($user, $new_nick, $new_time) = @_;
    my $old_nick = $user->name;
    
    # in use (we have to check manually here before sending NICK messages)
    my $in_use = $pool->nick_in_use($new_nick);
    return if $in_use && $in_use != $user;
    
    # tell ppl
    $user->send_to_channels("NICK $new_nick")
        unless $new_nick eq $old_nick;
    
    # do change
    return $user->change_nick($new_nick, $new_time);
}

# ->do_privmsgnotice()
#
# Handles a PRIVMSG, NOTICE, or TAGMSG. Notifies local users and uplinks when
# necessary.
#
# $command  one of 'privmsg', 'notice', or 'tagmsg'.
#
# $source   user or server object which is the source of the method.
#
# $message  the message text as it was received (ignored for TAGMSG).
#
# %opts     a hash of options:
#
#       force           if specified, the can_privmsg, can_notice, and
#                       can_message events will not be fired. this means that
#                       any modules that prevent the message from being sent OR
#                       that modify the message will NOT have an effect on this
#                       message. used when receiving remote messages.
#
#       dont_forward    if specified, the message will NOT be forwarded to other
#                       servers if the user is not local.
#
#       source_msg      the message object as it was received, if any. its
#                       client-only tags are relayed, and if it came from a
#                       server, its msgid and time are kept.
#
#       tags            message tags to use instead of those determined from
#                       source_msg (see message::privmsgnotice_tags()).
#
sub do_privmsgnotice {
    my ($user, $command, $source, $message, %opts) = @_;
    my $source_user = $source->isa('user') ? $source : undef;
    $command   = uc $command;
    my $lc_cmd = lc $command;
    my $is_tagmsg = $command eq 'TAGMSG';
    $message = '' if $is_tagmsg;

    # it's a user. fire the can_* events.
    if ($source_user && !$opts{force}) {

        # the can_* events may modify the message, so we pass a
        # scalar reference to it.

        # can_message, can_notice, can_privmsg,
        # can_message_user, can_notice_user, can_privmsg_user
        my @args = ($user, \$message, $lc_cmd);
        my $can_fire = $source_user->fire_events_together(
            [  can_message          => @args ],
            [  can_message_user     => @args ],
            [ "can_${lc_cmd}"       => @args ],
            [ "can_${lc_cmd}_user"  => @args ]
        );

        # the can_* events may stop the event, preventing the message from
        # being sent to users or servers.
        if ($can_fire->stopper) {

            # if the message was blocked, fire cant_* events.
            my @args = ($user, $message, $can_fire, $lc_cmd);
            my $cant_fire = $source_user->fire_events_together(
                [  cant_message         => @args ],
                [  cant_message_user    => @args ],
                [ "cant_${lc_cmd}"      => @args ],
                [ "cant_${lc_cmd}_user" => @args ]
            );

            # the cant_* events may be stopped. if this happens, the error
            # messages as to why the message was blocked will NOT be sent.
            my @error_reply = ref_to_list($can_fire->{error_reply});
            if (!$cant_fire->stopper && @error_reply) {
                $source_user->numeric(@error_reply);
            }

            # the can_* event was stopped, so don't continue.
            return;
        }
    }

    # tell them of away if set. the source's server does this.
    if ($source_user && $source_user->is_local &&
      $command eq 'PRIVMSG' && length $user->{away}) {
        $source_user->numeric(RPL_AWAY => $user->name, $user->{away});
    }

    # the message as it is sent to clients. every copy shares the same tags.
    my $tags = $opts{tags} ||=
        message::privmsgnotice_tags($source, $opts{source_msg});
    my $msg = message->new(
        source      => $source,
        command     => $command,
        params      => [ $user->name, $is_tagmsg ? () : $message ],
        sentinel    => !$is_tagmsg,
        tags        => $tags
    );

    # the user is local.
    if ($user->is_local) {

        # the can_receive_* events may modify the message as it appears to the
        # target user, so we pass a scalar reference to a copy of it.
        my $my_message = $message;

        # fire can_receive_* events.
        my @args = ($user, \$my_message, $lc_cmd);
        my $recv_fire = $user->fire_events_together(
            [  can_receive_message          => @args ],
            [  can_receive_message_user     => @args ],
            [ "can_receive_${lc_cmd}"       => @args ],
            [ "can_receive_${lc_cmd}_user"  => @args ]
        );

        # the can_receive_* events may stop the event, preventing the user
        # from ever seeing the message. TAGMSG is only sent to clients
        # with message-tags.
        if (!$recv_fire->stopper &&
          (!$is_tagmsg || $user->has_cap('message-tags'))) {
            $user->_send_privmsgnotice($msg, $my_message, $source_user);
        }
    }

    # the user is remote. check if dont_forward is true.
    # the text is sent as the can_* events left it.
    elsif (!$opts{dont_forward}) {
        $user->forward(privmsgnotice =>
            $command, $source, $user,
            $message, %opts
        );
    }

    # echo-message: the source sees the message as it was sent.
    $source_user->send($msg) if $source_user && $source_user->is_local &&
        $source_user->has_cap('echo-message') &&
        (!$is_tagmsg || $source_user->has_cap('message-tags'));

    # fire privmsg, notice, or tagmsg event.
    $user->fire($lc_cmd => $source, $message, $tags);

    return 1;
}

# send a PRIVMSG, NOTICE, or TAGMSG to this local user, whose view of the text
# may differ from that of others.
sub _send_privmsgnotice {
    my ($user, $msg, $my_message, $source_user) = @_;
    my $conn = $user->conn or return;

    # the can_receive_* events changed the text.
    if ($msg->{command} ne 'TAGMSG' && $my_message ne $msg->param(1)) {
        $msg = $msg->copy;
        $msg->{params}[1] = $my_message;
    }

    # labeled-response: when users message themselves, the copy they receive
    # is not part of the response. only the echo is.
    local $conn->{labeled} if $source_user && $source_user == $user;

    $user->send($msg);
}

sub do_privmsgnotice_local {
    my ($user, $command, $source, $message, %opts) = @_;
    return $user->do_privmsgnotice(
        $command, $source, $message, %opts,
        dont_forward => 1
    );
}

# handle a mode string, send to the local user, send to other servers.
sub do_mode_string { _do_mode_string(undef, @_) }

# same as do_mode_string() except it does not send to other servers.
sub do_mode_string_local { _do_mode_string(1, @_) }

# $user->send_to_channels($message, %opts)
#
# send to all members of channels in common with a user.
# the source user does not need to be local.
#
# the source user will receive the message as well if it's local,
# regardless of whether it has joined any channels, unless it is still
# registering. what it needs to know about changes during registration is
# sent after the welcome.
#
# with the monitor option, local users who monitor this user and have
# extended-monitor are included too, as found by the extended_monitor event.
# they are subject to the same options, so they still need the cap.
#
# returns the hashref of users affected.
#
sub send_to_channels {
    my ($user, $message, %opts) = @_;
    $opts{no_self} = 1 if $user->is_local && !$user->{init_complete};

    my @watchers;
    $user->fire(extended_monitor => \@watchers)
        if delete $opts{monitor};

    return sendfrom_to_many_with_opts(
        $user,
        $message,
        \%opts,
        $user, (map { $_->users } $user->channels), @watchers
    );
}

# tags describing this user for messages from it (account-tag, bot-mode,
# oper-tag)
sub message_tags {
    my $user = shift;
    my %tags;
    $tags{account} = $user->{account}{name} if $user->{account};
    $tags{bot} = $message::TRUE if $user->is_mode('bot');
    my $oper = message::oper_tag($user);
    $tags{'draft/oper'} = $oper if defined $oper;
    return %tags;
}

##########################
### LOCAL-ONLY METHODS ###
################################################################################

# handle incoming data.
sub handle                  { _handle_with_opts(undef, @_[0,1]) }
sub handle_with_opts        { _handle_with_opts(undef, @_)      }

# data to send to this user. strings are sent as they are, with the source
# prepended if there is one. message objects are serialized for the user,
# preceded by the start of their batch if the user hasn't received it yet.
sub _get_data {
    my ($user, $source, @items) = @_;
    my @data;
    foreach my $item (@items) {
        next if !defined $item;

        # message object
        if (blessed $item && $item->isa('message')) {
            push @data, $user->_batch_start($item->{batch});
            push @data, length $source ?
                connection::_with_source($item, $source) : $item;
        }

        # arrayref
        elsif (ref $item eq 'ARRAY') {
            push @data, $user->_get_data($source, @$item);
        }

        # string
        elsif (!ref $item) {
            push @data, length $source ? ":$source $item" : $item;
        }

        else {
            L("not sure how to send '$item'");
        }
    }
    return @data;
}

# the start of a batch (and of any batch it is nested in) for this user,
# if the user has the batch capability and hasn't received it yet.
sub _batch_start {
    my ($user, $batch) = @_;
    return if !$batch || !$user->has_cap('batch');
    return if $batch->{sent_batch}{ $user->id }++;
    return ($user->_batch_start($batch->{batch}), $batch);
}

# send data to a local user.
sub send {
    &_check_local or return;
    my $user = shift;
    $user->conn->send($user->_get_data(undef, @_));
}

# send data with a source.
sub sendfrom {
    &_check_local or return;
    my ($user, $source) = (shift, shift);
    $user->conn->send($user->_get_data($source, @_));
}

# send data with this server as the source.
sub sendme {
    my $user = shift;
    $user->sendfrom($me->{name}, @_);
}

# convenient for $server->forward
sub forward {
    my $user = shift;
    $user->location->forward(@_);
}

# CAP shortcuts.
# a remote user has no capabilities as far as we know.
sub has_cap    { my $conn = shift->conn or return; $conn->has_cap(@_) }
sub add_cap    { &_check_local or return; shift->conn->add_cap(@_)    }
sub remove_cap { &_check_local or return; shift->conn->remove_cap(@_) }

# standard-replies shortcuts.
sub sendstd  { &_check_local or return; shift->conn->sendstd(@_)  }
sub sendnote { &_check_local or return; shift->conn->sendnote(@_) }
sub sendwarn { &_check_local or return; shift->conn->sendwarn(@_) }
sub sendfail { &_check_local or return; shift->conn->sendfail(@_) }
sub sendstd_cap { &_check_local or return; shift->conn->sendstd_cap(@_) }

# RPL_ISUPPORT, in a draft/isupport batch if the user has the caps for it.
sub send_isupport { &_check_local or return; shift->conn->send_isupport }

# labeled-response: see connection::label_async().
sub label_async { my $conn = shift->conn or return; $conn->label_async }

sub conn {
    my $conn = shift->{conn};
    return if !$conn || !blessed $conn;
    return $conn;
}

############################
### PROCEDURAL FUNCTIONS ###
################################################################################

# user::sendfrom_to_many($from, $message, @users)
#
# send to a number of users but only once per user.
# returns the hashref of users affected.
#
sub sendfrom_to_many {
    my ($from, $message, @users) = @_;
    return sendfrom_to_many_with_opts(
        $from,
        $message,
        undef,
        @users
    );
}

# user::sendfrom_to_many($from, $message, \%opts, @users)
#
#       $from may be a source string or a user or server object. messages from
#       a user carry the tags describing that user (see ->message_tags()).
#
#       $message may be a message object or data, or a code reference that
#       returns one of those for the user it is passed
#
#       ignore          skip a specific user that may be in @users
#       no_self         skip the source user if he's in @users
#       cap             skip users without the specified caps
#       alt             if 'cap' is provided, this is sent to users without it
#       batch           batch message object
#
sub sendfrom_to_many_with_opts {
    my ($from, $message, $opts, @users) = @_;
    my %opts = %{ $opts && ref $opts eq 'HASH' ? $opts : {} };

    # the source might be an object.
    my $from_user = blessed $from && $from->isa('user') ? $from : undef;
    my %tags = $from_user ? $from_user->message_tags : ();
    $from = $from->full if blessed $from;

    # a message with tags or in a batch is sent as an object, the same one for
    # each user. the tags each user receives depend on its capabilities.
    my %objects;
    my $prepare = sub {
        my $msg = shift;
        return $msg if !blessed $msg && !%tags && !$opts{batch};
        return $objects{$msg} //= do {
            my $obj = blessed $msg ? $msg->copy : message->new(data => $msg);
            $obj->{source} = $from if length $from;
            $obj->set_tag($_ => $tags{$_}) for keys %tags;
            $obj->set_batch($opts{batch});
            $obj;
        };
    };

    # consider each provided user
    my %sent_to;
    USER: foreach my $user (@users) {
        my $this_message = $message;

        # not a local user or already sent to
        next USER if !$user->is_local;
        next USER if $sent_to{$user};

        # told not to sent to self
        if ($opts{no_self}) {
            next USER if $from_user ? $user == $from_user :
                length $from && $user->full eq $from;
        }

        # told to ignore this person
        if ($opts{ignore}) {
            next USER if ref $opts{ignore} eq 'CODE' && $opts{ignore}($user);
            next USER if $opts{ignore} == $user;
        }

        # lacks the required caps. if there's an alternative, use that.
        # otherwise, skip this person.
        CAP: foreach my $cap (ref_to_list($opts{cap})) {
            next CAP  if $user->has_cap($cap);
            next USER if !defined $opts{alt};
            $this_message = $opts{alt};
            last CAP;
        }

        # the message may depend on the user.
        $this_message = $this_message->($user)
            if ref $this_message eq 'CODE';

        # Safe point - we will send $this_message to the user
        $this_message = $prepare->($this_message);
        blessed $this_message ?
            $user->send($this_message) :
            $user->sendfrom($from, $this_message);
        $sent_to{$user}++;
    }

    return \%sent_to;
}

# send to all local users
sub sendfrom_to_all {
    my ($from, $message) = @_;
    return sendfrom_to_all_with_opts(
        $from,
        $message,
        undef
    );
}

# send to all local users with opts
sub sendfrom_to_all_with_opts {
    my ($from, $message, $opts) = @_;
    sendfrom_to_many_with_opts($from, $message, $opts, $pool->real_local_users);
}

#########################
### INTERNAL USE ONLY ###
################################################################################

# check for local user
sub _check_local {
    my $user = $_[0];
    if (!$user->is_local) {
        my $sub = (caller 1)[3];
        L("Attempted to call ->${sub}() on nonlocal user!");
        return;
    }
    return unless $user->conn;
    return @_;
}

# send welcomes
sub _new_connection {
    &_check_local or return;
    my $user = shift;
    $user->fire('welcoming');

    # set modes.
    # note: we don't use do_mode_string() because we wait until afterward to send MODE.
    $user->handle_mode_string(conf qw/users automodes/);
    $user->set_mode('ssl') if $user->{ssl};
    $user->fire('initially_set_modes');

    # tell other servers
    broadcast(new_user => $user);
    broadcast(away => $user) if length $user->{away}; # draft/pre-away
    $user->fire('initially_propagated');
    $user->{initially_propagated}++;

    # send numerics.
    my $network = conf('server', 'network') // conf('network', 'name');
    $user->numeric(RPL_WELCOME  => $network, $user->name, $user->{ident}, $user->{host});
    $user->numeric(RPL_YOURHOST => $me->{name}, v('TNAME').q(-).v('VERSION'));
    $user->numeric(RPL_CREATED  => irc_time(v('START')));
    $user->numeric(RPL_MYINFO   =>
        $me->{name},
        v('SNAME').q(-).v('NAME').q(-).v('VERSION'),
        $pool->user_mode_string,
        $pool->channel_mode_string
    );
    $user->send_isupport;
    $user->numeric(RPL_YOURID => $user->{uid})
        if conf('users', 'notify_uid');


    # LUSERS and MOTD
    $user->handle('LUSERS');
    $user->handle('MOTD');

    # send mode string
    $user->sendfrom($user->name, "MODE $$user{nick} :".$user->mode_string);
    $user->numeric(RPL_HOSTHIDDEN => $user->{cloak})
        if $user->{cloak} ne $user->{host};
    $user->{init_complete} = 1;

    # a user who logged in while registering (SASL) may be opered by account.
    $user->oper_by_account if $user->{account};

    return 1;
}

sub _handle_with_opts {
    my ($allow_nonlocal, $user, $line, %opts) = @_;

    # nonlocal user on ->handle() or some other safe method.
    return if !$allow_nonlocal && !$user->is_local;

    my $msg = blessed $line ? $line : message->new($line);

    # fire commands with options.
    my @events = $user->_events_for_message($msg);
    my $fire = $user->prepare(@events)->fire('safe', data => \%opts);

    # 'safe' with exception.
    if (my $e = $fire->exception) {
        my $stopper = $fire->stopper;
        my $cmd = $msg->command;
        notice(exception => "Error in ->handle($cmd) from $stopper: $e");
        return;
    }

    return $msg;
}

# returns the events for an incoming message.
sub _events_for_message {
    my ($user, $msg) = @_;
    my $cmd = $msg->command;
    return (
        [ $user,  message       => $msg ],
        [ $user, "message_$cmd" => $msg ]
    );
}

# handle mode string, notify user if local, tell other servers.
#
# $no_prop = do not propagate the mode change
#
sub _do_mode_string {
    my ($no_prop, $user, $mode_str, $force) = @_;

    # handle it, regardless if local or remote.
    my $result = $user->handle_mode_string($mode_str, $force) or return;

    # remote user. we don't tell him or other servers; the server command
    # handler which got the change relays the result.
    return $result if !$user->is_local;
    return if $user->is_local  && !$user->{init_complete};  # local user not done registering

    # tell the user himself..
    $user->sendfrom($user->name, "MODE $$user{nick} :$result")
        if $user->is_local && length $result > 1;

    # tell other servers.
    broadcast(umode => $user, $result)
        unless $no_prop;

    return $result;
}

$mod
