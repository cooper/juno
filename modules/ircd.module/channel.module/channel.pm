# Copyright (c) 2009-17, Mitchell Cooper
#
# @name:            "ircd::channel"
# @package:         "channel"
# @description:     "represents an IRC channel"
# @version:         ircd->VERSION
#
# @no_bless
# @preserve_sym
#
# @author.name:     "Mitchell Cooper"
# @author.website:  "https://github.com/cooper"
#
package channel;

use warnings;
use strict;
use 5.010;
use parent 'Evented::Object';

use modes;
use utils qw(conf v notice match ref_to_list cut_to_length irc_lc broadcast);
use List::Util qw(first max);
use Scalar::Util qw(blessed looks_like_number);

our ($api, $mod, $pool, $me);

our $LEVEL_SPEAK_MOD    = -2;   # level needed to speak when moderated or banned
our $LEVEL_SIMPLE_MODES = -1;   # level needed to set simple modes

#   === Channel mode types ===
#
#   type            n   description                                 e.g.
#   ----            -   -----------                                 ----
#
#   normal          0   never has a parameter                       +m
#
#   parameter       1   requires parameter when set and unset       n/a
#
#   parameter_set   2   requires parameter only when set            +l
#
#   list            3   list-type mode                              +b
#
#   status          4   status-type mode                            +o
#
#   key             5   like type 1 but visible only to members     +k
#                       and consumes parameter when unsetting
#                       only if present (keys are very particular!)
#

# create a channel.
sub new {
    my ($class, %opts) = @_;
    return bless {
        users => [],
        modes => {},
        %opts
    }, $class;
}

# channel mode is set.
sub is_mode {
    my ($channel, $name) = @_;
    return $channel->{modes}{$name};
}

# current parameter for a set mode, if any.
# note that this may be an object, string, or hash reference.
sub mode_parameter {
    my ($channel, $name) = @_;
    return if !$channel->{modes}{$name};
    return $channel->{modes}{$name}{parameter};
}

# low-level mode set.
# takes an optional parameter.
# $channel->set_mode('moderated');
# $channel->set_mode(limit => 15);
sub set_mode {
    my ($channel, $name, $parameter) = @_;
    $channel->{modes}{$name} = {
        parameter => $parameter,
        time      => time
        # list for list modes and status
    };
    D("$$channel{name} +$name");
    return 1
}

# low-level mode unset.
# $channel->unset_mode('moderated');
sub unset_mode {
    my ($channel, $name) = @_;
    return unless $channel->is_mode($name);
    delete $channel->{modes}{$name};
    D("$$channel{name} -$name");
    return 1;
}

# set the mlock to a moderef
# the parameters of these modes do not matter at all
# (in some cases it cannot be known what they really even are)
# except for list modes, in which case they are significant (juno-only feature)
sub set_mlock {
    my ($channel, $mlock) = @_;
    if (!$mlock) {
        undef $channel->{mlock};
        D("$$channel{name} MLOCK disabled");
        return;
    }
    $channel->{mlock} = $mlock;
    my $str = $mlock->to_string($me, 1);
    D("$$channel{name} MLOCK $str");
}

sub mlock { shift->{mlock} }

# returns true if a list has something.
# $what may be a string or object with string overload (e.g. user).
sub list_has {
    my ($channel, $name, $what) = @_;
    return unless $channel->{modes}{$name};
    return 1 if defined first { $_ eq $what } $channel->list_elements($name);
}

# something matches in an expression list.
# returns the match if there is one.
# $what may be a real mask or a user object.
sub list_matches {
    my ($channel, $name, $what) = @_;
    return unless $channel->{modes}{$name};
    return first { match($what, $_) } $channel->list_elements($name);
}

# returns an array of list elements.
sub list_elements {
    my ($channel, $name, $all) = @_;
    return unless $channel->{modes}{$name};
    my @list = ref_to_list($channel->{modes}{$name}{list});
    if ($all)  { return @list }
    return map { $_->[0]      } @list;
}

# returns the number of elements in a list
sub list_count {
    my ($channel, $name) = @_;
    my @items = $channel->list_elements($name, 1);
    return scalar @items;
}

# returns true if a list is full.
# hooks to the channel.max_list_entries can set the {max} return value.
# the last-called one will take precedence, so use 'before' hints in
# conjunction with ->stop
sub list_is_full {
    my ($channel, $name) = @_;
    my $fire = $channel->fire(max_list_entries => $name);
    my $max = $fire->{max} // conf('channels', 'max_bans');
    return $channel->list_count($name) >= $max;
}

# adds something to a list mode.
sub add_to_list {
    my ($channel, $name, $parameter, %opts) = @_;

    # no duplicates plz
    return if $channel->list_has($name, $parameter);

    # first item
    $channel->{modes}{$name} ||= {
        time => time,
        list => []
    };

    # add it
    D("$$channel{name}: adding $parameter to $name list");
    my $ref = [ $parameter, \%opts ];
    push @{ $channel->{modes}{$name}{list} }, $ref;

    return 1;
}

# removes something from a list.
# returns true if something was removed.
sub remove_from_list {
    my ($channel, $name, $what) = @_;

    # grep it out
    my @old = ref_to_list($channel->{modes}{$name}{list});
    my @new = grep { $_->[0] ne $what } @old;
    
    # nothing changed
    return if @old == @new;
    
    $channel->{modes}{$name}{list} = \@new;
    D("$$channel{name}: removing $what from $name list");
    return 1;
}

# low-level user join
sub add {
    my ($channel, $user) = @_;
    return if $channel->has_user($user);

    # add the user to the channel
    push @{ $channel->{users} }, $user;
    
    # notify ppl
    notice(channel_join => $user->notice_info, $channel->name)
        unless $user->location->{is_burst};
    return $channel->{time};
}

# low-level user remove.
# this could be due to any of part, quit, kick, server quit, etc.
sub remove {
    my ($channel, $user) = @_;

    # remove the user from status lists
    foreach my $name (keys %{ $channel->{modes} }) {
        $channel->remove_from_list($name, $user)
            if $me->cmode_type($name) == MODE_STATUS;
    }

    # remove the user.
    my @new = grep { $_ != $user } $channel->users;
    $channel->{users} = \@new;

    # delete the channel if this is the last user.
    $channel->destroy_maybe();

    return 1;
}

# user is on channel.
sub has_user {
    my ($channel, $user) = @_;
    return first { $_ == $user } $channel->users;
}

# low-level channel time set.
sub set_time {
    my ($channel, $time) = @_;
    L("warning: setting time to a newer time! $$channel{time} -> $time")
        if $time > $channel->{time};
    $channel->{time} = $time;
    $channel->fire('time_changed');
}

# ->handle_modes()
#
# handles named modes at a low level.
#
# you may want to use ->do_modes() or ->do_mode_string() instead,
# as these are high-level methods which also notify local clients and uplinks.
#
# See issues #77 and #101 for background information.
#
sub handle_modes {
    my ($channel, $source, $modes, $force, $unloaded) = @_;
    my ($param_length, $ban_length);
    my $changes = modes->new;
    my $mlock = $channel->{mlock};
    my $local_user = $source;
    undef $local_user if !$source->isa('user') || !$source->is_local;
    
    # apply each mode.
    MODE: foreach ($modes->stated) {
        my ($state, $name, $param) = @$_;

        # find the mode type.
        my $type = $me->cmode_type($name);
        if ($type == MODE_UNKNOWN) {
            D("Mode '$name' is not known to this server; skipped");
            next MODE;
        }

        # if the mode requires a parameter but one was not provided,
        # we have no choice but to skip this.
        #
        # these are returned by ->cmode_takes_parameter: NOT mode types
        #     1 = always takes param
        #     2 = takes param, but valid if there isn't,
        #         such as list modes like +b for viewing
        #
        my $takes = $me->cmode_takes_parameter($name, $state) || 0;
        if (!defined $param && $takes == 1) {
            D("Mode '$name' is missing a parameter; skipped");
            next MODE;
        }

        # parameters have to have length and can't start with colons.
        if (defined $param && (!length $param || substr($param, 0, 1) eq ':')) {
            D("Mode '$name' has malformed parameter '$param'; skipped");
            next MODE;
        }

        # check mlock for local users without force
        # for list modes, this is checked in cmode_banlike handler
        if (!$force && $mlock && $type != MODE_LIST &&
            $local_user && $mlock->has($name)) {
            my $letter = $me->cmode_letter($name);
            $source->numeric(ERR_MLOCKRESTRICTED => $letter, $channel->name);
            next MODE;
        }

        # status mode parameters must be user objects at this point.
        if ($type == MODE_STATUS and !blessed $param || !$param->isa('user')) {
            $source->numeric(ERR_NOSUCHNICK => $param) if $local_user;
            next MODE;
        }

        # truncate the parameter, if necessary.
        #
        # consider: truncating bans might be a bad idea; it could have weird
        # results if the ban length limit is inconsistent across servers...
        # charybdis seems to send ERR_INVALIDBAN instead.
        #
        if (defined $param) {
            $param_length ||= conf('channels', 'max_param_length');
            $ban_length   ||= conf('channels', 'max_ban_length');
            $param = cut_to_length(
                $type == MODE_LIST ? $ban_length : $param_length,
                $param
            );
        }

        # don't allow this mode to be changed if the test fails
        # *unless* force is provided.
        my $fire_method = $unloaded ?
            'fire_unloaded_channel_mode' : 'fire_channel_mode';
        my ($win, $mode) = $pool->$fire_method($channel, $name, {
            channel => $channel,        # the channel
            server  => $me,             # the server perspective
            source  => $source,         # the source of the mode change
            state   => $state,          # setting or unsetting
            name    => $name,           # the mode name
            param   => $param,          # the parameter for this particular mode
            force   => $force,          # true if permissions should be ignored
            # source can set simple modes.
            has_basic_status => $force || $source->isa('server') ? 1
                                : $channel->user_has_basic_status($source)
        });

        # Determining whether to send ERR_CHANOPRIVSNEEDED
        #
        # Source is a local user?
        #   No..................................... DO NOT SEND
        #   Yes. Mode block set send_no_privs?
        #       Yes................................ SEND
        #       No. Mode block returned true?
        #           Yes............................ DO NOT SEND
        #           No. User has +h or higher?
        #               Yes........................ DO NOT SEND
        #               No. Mode block set hide_no_privs?
        #                   Yes.................... DO NOT SEND
        #                   No..................... SEND
        #
        if ($local_user) {
            my $no_status = !$win && !$mode->{has_basic_status}
                && !$mode->{hide_no_privs};
            my $yes = $mode->{send_no_privs} || $no_status;
            $source->numeric(ERR_CHANOPRIVSNEEDED => $channel->name) if $yes;
        }

        # block returned false; cancel the change.
        next MODE if !$win;

        # if this mode requires a parameter but none is present at this point,
        # this means a mode block set the {param} to undef. we cannot continue.
        #
        # this also catches banlike modes when viewing the list.
        # they require a parameter when setting or unsetting, so even though
        # $win is true when viewing the list, this will prevent the mode from
        # appearing in the resultant.
        #
        $param = $mode->{param};
        next MODE if !defined $param && $takes;
        
        # the mode name may have been changed by the handler
        $name = $mode->{name};

        # SAFE POINT:
        # from here we can assume that the mode will be set or unset.
        # it has passed all the tests and will certainly be applied.

        # it is a "normal" type mode.
        if ($type == MODE_NORMAL) {
            my $do = $state ? 'set_mode' : 'unset_mode';
            $channel->$do($name);
        }

        # it is a mode with a simple parameter.
        # does not include lists, status modes, or key.
        elsif ($type == MODE_PARAM || $type == MODE_PSET) {
            $channel->set_mode($name, $param)   if  $state;
            $channel->unset_mode($name)         if !$state;
        }

        # add it to the list of changes.
        $changes->push_stated_mode($state, $name => $param);
    }

    $channel->fire(modes_changed => $changes) if $changes->count;
    return $changes;
}

# ->handle_mode_string()
#
# handles a mode string at a low level.
#
# this is a low-level function that only sets the modes.
# you probably want to use ->do_mode_string(), which sends to users and servers.
#
sub handle_mode_string {
    my ($channel, $server, $source, $mode_str, $force, $over_protocol) = @_;

    # extract the modes.
    my $changes = modes->new_from_string($server, $mode_str, $over_protocol);

    # handle the modes.
    return $channel->handle_modes($source, $changes, $force);

}

# return a moderef for all modes.
sub all_modes {
    my $channel = shift;
    return $channel->modes_with('inf');
}

# return a moderef from the provided mode names.
sub modes_with  { _modes_with($me, @_) }
sub _modes_with {
    my ($server, $channel, @mode_names) = @_;
    my @all_modes = keys %{ $channel->{modes} };
    my $modes = modes->new;

    # replace numbers with mode names.
    @mode_names = map {
        my $matcher = modes::_get_matcher($_);
        grep $matcher->($_), @all_modes;
    } @mode_names;

    # add each mode by name.
    foreach my $name (@mode_names) {
        my $type = $me->cmode_type($name);
        my $ref  = $channel->{modes}{$name} or next;
        next if $type == MODE_UNKNOWN;

        # list/status modes. add each string or user object.
        if ($ref->{list}) {
            $modes->push_mode($name => $_)
                for $channel->list_elements($name);
            next;
        }

        # otherwise it has either zero or one parameters.
        # either the value of the parameter or undef will be pushed.
        $modes->push_mode($name => $ref->{parameter});
    }

    return $modes;
}

# return a mode string in the perspective of $server with the
# provided mode names.
sub mode_string_with {
    my ($channel, $server, @mode_names) = @_;
    my $modes = _modes_with($server, $channel, @mode_names);

    # ($over_protocol, $organize, $skip_checks)
    my $user_string   = $modes->to_string($server, 0, 1, 1);
    my $server_string = $modes->to_string($server, 1, 1, 1);

    return ($user_string, $server_string);
}

# returns a +modes string.
sub mode_string {
    my ($channel, $server) = @_;
    # acceptable types are 0 (normal), 1 (parameter), 2 (parameter_set)
    return $channel->mode_string_with($server, 0, 1, 2);
}

# includes ALL modes, even +k
#
# returns a string for users and a string for servers
# $no_status = all but status modes
#
# returns both a user string and a server string.
#
sub mode_string_all {
    my ($channel, $server, $no_status) = @_;
    return $channel->mode_string_with($server, $no_status ? -inf : 'inf');
}

# returns true only if the passed user is in
# the passed status list.
sub user_is {
    my ($channel, $user, $what) = @_;
    $what = _get_status_mode($channel, $what);
    return 1 if $channel->list_has($what, $user);
    return;
}

# check if a user has at least a certain level
sub user_is_at_least {
    my ($channel, $user, $level) = @_;
    $level = _get_level($channel, $level);
    return $channel->user_get_highest_level($user) >= $level;
}

# returns true value only if the passed user has status
# greater than or equal to halfop
sub user_has_basic_status {
    my ($channel, $user) = @_;
    return $channel->user_get_highest_level($user) >= $LEVEL_SIMPLE_MODES;
}

# get the highest level of a user
# returns -inf if they have no status
# [letter, symbol, name]
sub user_get_highest_level {
    my ($channel, $user) = @_;
    return -inf if !$channel->has_user($user);
    return ($channel->user_get_levels($user))[0] // -inf;
}

# get all the levels of a user
sub user_get_levels {
    my ($channel, $user) = @_;
    return if !$channel->has_user($user);
    my @levels;
    foreach my $level (sort { $b <=> $a } keys %ircd::channel_mode_prefixes) {
        my ($letter, $symbol, $name) =
            ref_to_list($ircd::channel_mode_prefixes{$level});
        push @levels, $level if $channel->list_has($name, $user);
    }
    return @levels;
}

# possibly convert a mode name to a level
sub _get_level {
    my ($channel, $level) = @_;
    return unless defined $level;

    # if it's not an num, convert mode name to level.
    if (!looks_like_number($level)) {
        my $found;
        foreach my $lvl (keys %ircd::channel_mode_prefixes) {
            my $name = $ircd::channel_mode_prefixes{$lvl}[2];
            next if $level ne $name;
            $level = $lvl;
            $found++;
            last;
        }
        return unless $found;
    }

    return $level;
}

# possibily convert a level to a mode name
sub _get_status_mode {
    my ($channel, $what) = @_;
    return unless defined $what;

    # if it's an num, check if they have that level specifically.
    if (looks_like_number($what)) {
        $what = $ircd::channel_mode_prefixes{$what}[2]; # name
    }

    return $what;
}

# true if user has a ban and no exempt
sub user_is_banned {
    my ($channel, $user) = @_;
    my $banned = $channel->list_matches('ban', $user);
    return $banned && !$channel->list_matches('except', $user);
}

# fetch the topic ref or return nothing if none is set.
sub topic {
    my $channel = shift;
    return $channel->{topic} if
        defined $channel->{topic}{topic} &&
        length  $channel->{topic}{topic};
    delete $channel->{topic};
    return;
}

# destroy the channel maybe
sub destroy_maybe {
    my $channel = shift;

    # there are still users in here!
    return if $channel->users;

    # an event said not to destroy the channel
    return if $channel->fire('can_destroy')->stopper;

    # delete the channel from the pool, purge events
    $pool->delete_channel($channel);
    $channel->delete_all_events();

    return 1;
}

# return users that satisfy a code
sub users_satisfying {
    my ($channel, $code) = @_;
    ref $code eq 'CODE' or return;
    return grep $code->($_), $channel->users;
}

# return users with a certain level or higher
sub users_with_at_least {
    my ($channel, $level) = @_;
    $level = _get_level($channel, $level);
    return $channel->users_satisfying(sub {
        $channel->user_get_highest_level(shift) >= $level;
    });
}

# returns users which belong to this server
sub all_local_users {
    my $channel = shift;
    return $channel->users_satisfying(sub { shift->is_local });
}

# returns real users which belong to this server
sub real_local_users {
    my $channel = shift;
    return $channel->users_satisfying(sub { shift->is_local && !$_->{fake} });
}

sub id    { irc_lc(shift->{name})   }   # channel ID, which is lc'd name
sub name  { shift->{name}           }   # channel name
sub users { @{ shift->{users} }     }   # list of users

# send NAMES.
sub send_names {
    my ($channel, $user, $no_endof) = @_;
    $user->is_local or return;

    my $in_channel = $channel->has_user($user);
    my $prefixes   = $user->has_cap('multi-prefix') ? 'prefixes' : 'prefix';

    # fire an event which allows modules to change the character.
    my $c = '=';
    $channel->fire(names_character => \$c);

    my ($i, @str) = -1;
    my $base_len = length $user->simulate_numeric(
        RPL_NAMREPLY => $c, $channel->name, ''
    );

    foreach my $a_user ($channel->users) {

        # some extension said not to show this user.
        # the first user is the one being considered;
        # the second is the one which initiated the NAMES.
        next if $channel->fire(show_in_names => $a_user, $user)->stopper;

        # if this user is invisible, do not show him unless the querier is in a
        # common channel or has the see_invisible flag.
        if ($a_user->is_mode('invisible')) {
            next if !$in_channel && !$user->has_flag('see_invisible');
        }

        my $nick_or_mask =
            $user->has_cap('userhost-in-names') ? $a_user->full : $a_user->name;
        my $new = $channel->$prefixes($a_user).$nick_or_mask;

        # check if we need to start a new line
        my $new_len = $base_len + length($new) + length($str[$i] // '');
        if ($i == -1 || $new_len + 3 > 512) {
            $str[++$i] = $new;
            next;
        }

        $str[$i] .= " $new";
    }

    # send out the NAMREPLYs, if any. if no users matched, none will be sent.
    # then, send out ENDOFNAMES unless told not to by the caller.
    $user->numeric(RPL_NAMREPLY   => $c, $channel->name, $_) foreach @str;
    $user->numeric(RPL_ENDOFNAMES =>     $channel->name    ) unless $no_endof;

}

# send mode information.
sub send_modes {
    my ($channel, $user) = @_;

    # create a mode string with all modes except status and list modes.
    # remove parameters if the user is not in the channel.
    # ->to_string($serv, $over_protocol, $organize, $skip_checks)
    my $mode_str = $channel->all_modes
        ->remove(MODE_LIST, MODE_STATUS)->to_string($me, 0, 1);
    $mode_str = (split ' ', $mode_str, 2)[0]
        unless $channel->has_user($user);

    $user->numeric(RPL_CHANNELMODEIS =>  $channel->name, $mode_str);
    $user->numeric(RPL_CREATIONTIME  =>  $channel->name, $channel->{time});
}

# send a message to all the local members.
sub send_all  {
    my $channel = shift;
    return $channel->sendfrom_all(undef, @_);
}

# send to members with a source.
sub sendfrom_all {
    my ($channel, $from, $message, %opts) = @_;
    return user::sendfrom_to_many_with_opts(
        $from,
        $message,
        \%opts,
        $channel->users
    );
}

# send to members with a capability.
# $alt = send this if the user doesn't have the cap
sub sendfrom_all_cap {
    my ($channel, $from, $message, $alt, $cap, %opts) = @_;
    return $channel->sendfrom_all($from, $message,
        %opts,
        cap => $cap,
        alt => $alt
    );
}

# send a notice from the server to all members.
sub notice_all {
    my ($channel, $what, $ignore, $local, $no_stars) = @_;
    $what = "*** $what" unless $no_stars;
    my %opts = (dont_forward => $local, force => 1);
    $channel->do_privmsgnotice(NOTICE => $me, $what, %opts);
    return 1;
}

# take the lower time of a channel and unset higher time stuff.
sub take_lower_time {
    my ($channel, $time, $ignore_modes) = @_;

    # the current time is older; keep it.
    return $channel->{time} if $time >= $channel->{time};

    # the new time is older; reset.
    D("locally resetting $$channel{name} time to $time");
    $channel->set_time($time);

    # unset all channel modes.
    unless ($ignore_modes) {
        # ($source, $modes, $force, $organize)
        $channel->do_modes_local($me, $channel->all_modes->invert, 1, 1);
        $channel->clear_all_invites;
    }

    # tell local users.
    # ($notice, $ignore, $local)
    $channel->notice_all("New channel time: ".scalar(localtime $time), 0, 1);
    return $channel->{time};
}

# returns the highest prefix a user has.
sub prefix {
    my ($channel, $user) = @_;
    my $level = $channel->user_get_highest_level($user);
    if (defined $level && $ircd::channel_mode_prefixes{$level}) {
        return $ircd::channel_mode_prefixes{$level}[1];
    }
    return q..;
}

# returns list of all prefixes a user has, greatest to smallest.
sub prefixes {
    my ($channel, $user) = @_;
    my $prefixes = '';
    foreach my $level (sort { $b <=> $a } keys %ircd::channel_mode_prefixes) {
        my ($letter, $symbol, $name) =
            ref_to_list($ircd::channel_mode_prefixes{$level});
        $prefixes .= $symbol if $channel->list_has($name, $user);
    }
    return $prefixes;
}

# true if the user has an invite outstanding
sub user_has_invite {
    my ($channel, $user) = @_;
    return 1 if $channel->{invite_pending}{ $user->id };
    return;
}

# clear the outstanding invite for a user
sub user_clear_invite {
    my ($channel, $user) = @_;
    delete $channel->{invite_pending}{ $user->id };
    delete $user->{invite_pending}{ $channel->id };
}

# clear all channel invites.
sub clear_all_invites {
    my $channel = shift;
    delete $channel->{invite_pending};
}

# ->attempt_join()
# see issue #76 for background information
#
# this is essentially a JOIN command handler - it checks that a local user can
# join a channel, deals with channel creation, set automodes, and more.
#
# this method CANNOT be used on remote users. note that this method MAY
# send out join and/or channel burst messages to servers.
#
# $new      = whether it's a new channel; this will deal with automodes
# $key      = provided channel key, if any. does nothing when $force
# $force    = do not check if the user is actually allowed to join
#
sub attempt_join {
    my ($channel, $user, $new, $key, $force) = @_;

    # the user is not local or is already on the channel.
    return if !$user->is_local || $channel->has_user($user);

    # if we're not forcing the join, check that the user is permitted to join.
    unless ($force) {

        # fire the event.
        my $can_fire = $user->fire(can_join => $channel, $key);

        # event was stopped; can't join.
        if ($can_fire->stopper) {
            my $cant_fire = $user->fire(cant_join => $channel, $can_fire);

            # if cant_join is canceled, do NOT send out the error reply.
            my @error_reply = ref_to_list($can_fire->{error_reply});
            if (!$cant_fire->stopper && @error_reply) {
                $user->numeric(@error_reply);
            }

            # if the channel was created for this join, don't leave it
            # behind empty.
            $channel->destroy_maybe if $new;

            # can_join was stopped; don't continue.
            return;
        }
    }

    # new channel. do automodes and whatnot.
    if ($new) {

        # early join. this allows the automodes to set statuses on the user.
        $channel->add($user);

        # find automodes. replace each instance of +user with the UID.
        my $str = conf('channels', 'automodes') || '';
        $str =~ s/\+user/$$user{uid}/g;

        # we're using ->handle_mode_string() because ->do_mode_string()
        # does only two other things:
        #
        # 1. sends the mode change to other servers
        # (we're doing that below with channel_burst)
        #
        # 2. sends the mode change to other users
        # (at this point, no one is in the new channel yet)
        #
        $channel->handle_mode_string($me, $me, $str, 1, 1);
    }

    # tell other servers
    if ($new) {
        broadcast(channel_burst => $channel, $me, $user);
    }
    else {
        broadcast(join => $user, $channel, $channel->{time});
    }

    # do the actual join. the $new means to allow the ->do_join_local() even
    # though the user might already be in there from the previous ->add().
    return $channel->do_join_local($user, $new);
}

# handle named modes, tell our local users, and tell other servers.
sub do_modes { _do_modes(undef, @_) }

# same as ->do_modes() except it never sends to other servers.
sub do_modes_local { _do_modes(1, @_) }

# ->do_modes() and ->do_modes_local()
#
# See issue #101 for the planning of these methods.
#
#   $source             the source of the mode change
#   $modes              named modes in an arrayref as described in issue #101
#   $force              whether to ignore permissions
#   $organize           whether to alphabetize and put positive changes first
#   $unloaded           true if the modes were recently unloaded
#
sub _do_modes {
    my $local = shift;
    my ($channel, $source, $modes, $force, $organize, $unloaded) = @_;
    
    # compatibility fix:
    # turn unblessed array ref into mode ref
    $modes = modes->new->push_modes($modes)
        if ref $modes eq 'ARRAY';
    
    $modes->count or return;

    # handle the mode.
    my $changes = $channel->handle_modes($source, $modes, $force, $unloaded);

    # if nothing changed, stop here.
    $changes && $changes->count or return;

    # tell the channel's users. this might be sent as multiple messages.
    #
    # ($over_protocol, $organize, $skip_checks)
    # $over_protocol is false here because we want nicks rather than UIDs.
    #
    foreach ($changes->to_strings($me, 0, $organize, 1)) {
        next unless length;
        $channel->sendfrom_all($source, "MODE $$channel{name} $_");
    }

    # stop here if it's not a local user or this server.
    return $changes if $local || !$source->is_local;

    # the source is our user or this server, so tell other servers.
    #
    # ($over_protocol, $organize, $skip_checks)
    # $over_protocol is true here because we want UIDs rather than nicks.
    # currently each protocol implementation has to split it when necessary.
    #
    # cmode => ($source, $channel, $time, $perspective, $mode_str)
    #
    my $mode_str = $changes->to_string($me, 1, $organize, 1);
    broadcast(cmode =>
        $source, $channel, $channel->{time},
        $me, $mode_str
    ) if length $mode_str;

    return $changes;
}

# handle a mode string, tell our local users, and tell other servers.
sub do_mode_string { _do_mode_string(undef, @_) }

# same as ->do_mode_string() except it never sends to other servers.
sub do_mode_string_local { _do_mode_string(1, @_) }

sub _do_mode_string {
    my ($local, $channel, $server, $source,
        $mode_str, $force, $over_protocol) = @_;

    # extract the modes.
    my $changes = modes->new_from_string($server, $mode_str, $over_protocol);

    # do the modes.
    return _do_modes($local,
        $channel, $source, $changes, $force, $over_protocol);
}

# ->do_privmsgnotice()
# ->do_privmsgnotice_local()
#
# Handles a PRIVMSG, NOTICE, or TAGMSG. Notifies local users and uplinks when necessary.
#
# $command  one of 'privmsg', 'notice', or 'tagmsg'.
#
# $source   user or server object which is the source of the method.
#
# $message  the message text as it was received (empty string for TAGMSG).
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
#                       servers by this method. this is used in protocol modules
#                       in conjunction with $msg->forward*() methods.
#
#       users           if specified, this list of users will be used as the
#                       destinations. they can be local, remote, or a mixture of
#                       both. when omitted, all non-deaf users of the channel
#                       will receive the message. any deaf user, whether local
#                       or remote and whether in @users or not, will NEVER
#                       receive a message.
#
#       op_moderated    if true, this message was blocked but will be
#                       sent to ops in a +z channel.
#
#       serv_mask       if provided, the message is to be sent to all
#                               users which belong to servers matching the mask.
#
#       atserv_nick     if provided, this is the nickname for a target@server
#                       message. if it is present, atserv_serv must also exist.
#
#       atserv_serv     if provided, this is the server OBJECT for a
#                       target@server message. if it is present, atserv_nick
#                       must also exist.
#
#       min_level       a status level which this message is directed to. the
#                       message will be sent to users with the prefix; e.g.
#                       @#channel or +#channel.
#
#       source_msg      the message object as it was received, if any. its
#                       client-only tags are relayed, and if it came from a
#                       server, its msgid and time are kept.
#
#       tags            message tags to use instead of those determined from
#                       source_msg (see message::privmsgnotice_tags()).
#
#       echo            if true, a local source user sees the message as it
#                       was sent, even without echo-message.
#
sub do_privmsgnotice {
    my ($channel, $command, $source, $message, %opts) = @_;
    my ($source_user, $source_serv) = ($source->user, $source->server);
    undef $source_serv if $source_user;
    $command   = uc $command;
    my $lc_cmd = lc $command;
    my $is_tagmsg = $command eq 'TAGMSG';
    $message = '' if $is_tagmsg;

    # find the destinations
    my @users;
    if ($opts{users}) {                             # explicitly specified
        @users = ref_to_list($opts{users});
    }
    elsif ($opts{op_moderated}) {                   # op moderated = all ops
        @users = $channel->users_with_at_least(0);
    }
    elsif (defined $opts{min_level}) {              # @#channel or similar
        @users = $channel->users_with_at_least($opts{min_level});
    }
    else {                                          # fall back to all users
        @users = $channel->users;
    }

    # nowhere to send it!
    return if !@users;

    # it's a user. fire the can_* events.
    if ($source_user && !$opts{force}) {

        # the can_* events may modify the message, so we pass a
        # scalar reference to it.

        # can_message, can_notice, can_privmsg,
        # can_message_channel, can_notice_channel, can_privmsg_channel
        my @args = ($channel, \$message, $lc_cmd);
        my $can_fire = $source_user->fire_events_together(
            [  can_message            => @args ],
            [  can_message_channel    => @args ],
            [ "can_${lc_cmd}"         => @args ],
            [ "can_${lc_cmd}_channel" => @args ]
        );

        # the can_* events may stop the event, preventing the message from
        # being sent to users or servers.
        if ($can_fire->stopper) {

            # if the message was blocked, fire cant_* events.
            # the original message is available to them as $can_fire->{source_msg}.
            $can_fire->{source_msg} = $opts{source_msg};
            my @args = ($channel, $message, $can_fire, $lc_cmd);
            my $cant_fire = $source_user->fire_events_together(
                [  cant_message            => @args ],
                [  cant_message_channel    => @args ],
                [ "cant_${lc_cmd}"         => @args ],
                [ "cant_${lc_cmd}_channel" => @args ]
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

    # send to @#channel if necessary
    my $target_name = $channel->name;
    if (defined $opts{min_level}) {
        my $prefix = $ircd::channel_mode_prefixes{ $opts{min_level} } or return;
        $prefix = $prefix->[1]; # [ letter, prefix, ... ]
        $target_name = $prefix.$target_name;
    }

    # the message as it is sent to clients. every copy shares the same tags.
    my $tags = $opts{tags} ||=
        message::privmsgnotice_tags($source, $opts{source_msg});
    my $msg = message->new(
        source      => $source,
        command     => $command,
        params      => [ $target_name, $is_tagmsg ? () : $message ],
        sentinel    => !$is_tagmsg,
        tags        => $tags
    );

    # tell channel members.
    my %sent;
    USER: foreach my $user (@users) {

        # this is the source! it may get an echo below.
        next USER if $source_user && $source_user == $user;

        # not telling remotes.
        next USER if !$user->is_local && $opts{dont_forward};

        # deaf users don't care.
        # if a server has all-deaf users, it will never receive the message.
        next USER if $user->is_mode('deaf');

        # the user is local.
        if ($user->is_local) {

            # TAGMSG is only sent to clients with message-tags.
            next USER if $is_tagmsg && !$user->has_cap('message-tags');

            # the can_receive_* events may modify the message as it appears to
            # the target user, so we pass a scalar reference to a copy of it.
            my $my_message = $message;

            # fire can_receive_* events.
            my @args = ($user, \$my_message, $lc_cmd);
            my $recv_fire = $user->fire_events_together(
                [  can_receive_message            => @args ],
                [  can_receive_message_channel    => @args ],
                [ "can_receive_${lc_cmd}"         => @args ],
                [ "can_receive_${lc_cmd}_channel" => @args ]
            );

            # the can_receive_* events may stop the event, preventing the user
            # from ever seeing the message.
            next USER if $recv_fire->stopper;

            $user->_send_privmsgnotice($msg, $my_message);
            next USER;
        }

        # Safe point - the user is remote.
        my $location = $user->location;

        # the source user is reached through this user's server,
        # or the source is the server we know the user from.
        next USER if $source_user && $location == $source_user->location;
        next USER if $source_serv && $location == $source_serv->location;
        
        # already sent to this server.
        next USER if $sent{$location};

        # the text as the can_* events left it. other servers deliver it as
        # it is, without firing them again.
        $location->forward(privmsgnotice =>
            $command, $source, $channel, $message, %opts
        );
        $sent{$location}++;
    }

    # echo-message: the source sees the message as it was sent.
    $source_user->send($msg) if $source_user && $source_user->is_local &&
        ($opts{echo} || $source_user->has_cap('echo-message')) &&
        (!$is_tagmsg || $source_user->has_cap('message-tags'));

    # fire privmsg, notice, or tagmsg event.
    $channel->fire($lc_cmd => $source, $message, $tags);

    return 1;
}

# this is just a wrapper that enables dont_forward
sub do_privmsgnotice_local {
    my ($channel, $command, $source, $message, %opts) = @_;
    return $channel->do_privmsgnotice(
        $command, $source, $message, %opts,
        dont_forward => 1
    );
}

# ->do_join_local()
#
# see issue #76 for background information
#
# 1. joins a user to the channel with ->add().
# 2. sends JOIN message to local users in common channels.
# 3. fires the user_joined event.
#
# note that this method is permitted for both local and remote users.
# it DOES NOT send join messages to servers. for local users whose joins
# should be broadcast, ->attempt_join() must be used.
#
# $allow_already = do not consider whether the user is already in the channel.
# this is useful for local channel creation.
#
sub do_join_local {
    my ($channel, $user, $allow_already) = @_;
    my $already = $channel->has_user($user);

    # add the user.
    return if $already && !$allow_already;
    $channel->add($user) unless $already;

    # remove pending invites.
    $channel->user_clear_invite($user);

    # for netjoin batch, use the one of the nearest server between this one
    # and the user's which is bursting.
    my $batch;
    for (my $serv = $user->server; $serv && $serv != $me; $serv = $serv->parent) {
        last if $batch = $serv->{netjoin_batch};
    }

    # for each user in the channel, send a JOIN message.
    my $act_name = $user->{account} ? $user->{account}{name} : '*';
    $channel->sendfrom_all_cap(
        $user,
        "JOIN $$channel{name} $act_name :$$user{real}",     # IRCv3.1
        "JOIN $$channel{name}",                             # RFC1459
        'extended-join',
        batch => $batch
    );

    # tell the users who care whether this person is away.
    my $away = $user->{away};
    $channel->sendfrom_all_cap(
        $user,
        sub { 'AWAY :'.user::away_reason_for($away, shift) },   # IRCv3.1
        undef,                  # no alternative
        'away-notify',
        ignore => $user         # don't send to the user himself
    ) if $user->{away};

    # if local, send topic and names.
    # with no-implicit-names, the client asks for NAMES when it wants them.
    # modules can tell the user more about the channel first, with the
    # local_user_joining event (draft/read-marker's MARKREAD, for one, has to
    # come before RPL_ENDOFNAMES).
    if ($user->is_local) {
        $channel->fire(local_user_joining => $user);
        $user->handle("TOPIC $$channel{name}") if $channel->topic;
        $channel->send_names($user)
            unless $user->has_cap('no-implicit-names');
    }

    # fire after join event.
    $channel->fire(user_joined => $user);

    return 1;
}

# ->do_part()
# ->do_part_local()
#
# handle a part for either a local or remote user.
#
#   $user       the parting user
#   $reason     part comment or undef for none
#

# handle a part and tell uplinks.
sub do_part {
    my ($channel, $user, $reason) = (shift, @_);
    my $ret = $channel->do_part_local(@_) or return;
    broadcast(part => $user, $channel, $reason);
    return $ret;
}

# handle a part locally for both local and remote users.
sub do_part_local {
    my ($channel, $user, $reason, $quiet) = @_;
    return if !$channel->has_user($user);

    # remove the user and tell the local channel users
    my $ureason = length $reason ? " :$reason" : '';
    $channel->sendfrom_all($user, "PART $$channel{name}$ureason");
    $channel->remove($user);

    # tell opers unless it's quiet
    notice(channel_part =>
        $user->notice_info, $channel->name, $reason // 'no reason')
        unless $quiet;

    return 1;
}

# ->do_topic()
# ->do_topic_local()
#
# handles a topic change. ignores newer topics.
# if the topic is an empty string or undef, it is unset.
# notifies users only if the text has actually changed.
#
# $source           source user or server to send TOPIC message from
# $topic            the new topic
# $setby            string for who set the topic
# $time             new topic TS
# $check_text       when true, do not send TOPIC unless text has changed
#
# returns true if the topic changed in any way, whether that be the text,
# setby, or topicTS.
#

sub do_topic {
    my ($channel, $source, $topic, $setby, $time) = (shift, @_);
    my $ret = $channel->do_topic_local(@_) or return;
    broadcast(topic => $source, $channel, $time, $topic);
    return $ret;
}

sub do_topic_local {
    my ($channel, $source, $topic, $setby, $time, $check_text) = @_;
    $topic //= '';

    # if we're checking the text, see if it has changed.
    my $existing = $channel->{topic};
    my $text_unchanged;
    $text_unchanged++ if
        $check_text   && $existing  &&
        length $topic && $topic eq $existing->{topic};
    $text_unchanged++ if
        $check_text   && !$existing &&
        !length $topic;

    # determine what has changed.
    if ($text_unchanged) {
        return if
            $setby eq $channel->{topic}{setby} &&
            $time  == $channel->{topic}{time};
    }

    # tell users.
    else {
        $channel->sendfrom_all(
            $source,
            "TOPIC $$channel{name} :$topic"
        );
    }

    # no length, so unsetting.
    if (!length $topic) {
        delete $channel->{topic};
    }

    # set a new topic.
    else {
        $channel->{topic} = {
            setby  => $setby,
            time   => $time,
            topic  => $topic,
            source => $source->server->id
        };
    }

    $channel->fire('topic_changed');
    return 1;
}

# ->do_kick()
# ->do_kick_local()
#
# handle a kick locally.
# remove the user from the channel.
#

# handle a kick and notify other servers.
sub do_kick {
    my ($channel, $user, $source, $reason) = (shift, @_);
    my $ret = $channel->do_kick_local(@_);
    broadcast(kick => $source, $channel, $user, $reason);
    return $ret;
}

# handle a kick. send it to local users.
sub do_kick_local {
    my ($channel, $user, $source, $reason) = @_;

    # fallback reason to source.
    $reason //= $source->name;

    # tell the local users of the channel.
    $channel->sendfrom_all(
        $source,
        "KICK $$channel{name} $$user{nick} :$reason"
    );

    notice(channel_kick =>
        $user->notice_info,
        $channel->name,
        $source->notice_info,
        $reason
    );

    return $channel->remove($user);
}

$mod
