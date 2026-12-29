# Copyright (c) 2014, matthew
#
# Created on mattbook
# Sun Jun 29 14:49:55 EDT 2014
# Limit.pm
#
# @name:            'Channel::Limit'
# @package:         'M::Channel::Limit'
# @description:     'adds channel user limit mode'
#
# @depends.bases+   'ChannelModes', 'UserNumerics'
#
# @author.name:     'Matthew Barksdale'
# @author.website:  'https://github.com/mattwb65'
#
package M::Channel::Limit;

use warnings;
use strict;
use 5.010;
use Scalar::Util 'looks_like_number';

our ($api, $mod, $pool);
my $MAX = ~0 >> 1;

# numerics
our %user_numerics = (
    ERR_CHANNELISFULL => [ 471, '%s :Channel is full' ]
);

# channel mode block
our %channel_modes = (
    limit => { code => \&cmode_limit }
);

sub init {

    # Hook on the can_join event to prevent joining a channel that is full
    $pool->on('user.can_join' => \&on_user_can_join, 'has.limit');

    return 1;
}

sub cmode_limit {
    my ($channel, $mode) = @_;
    $mode->{has_basic_status} or return;

    # always allow unsetting.
    return 1 if !$mode->{state};

    # not a number.
    return if !looks_like_number($mode->{param});

    # determine the value.
    $mode->{param} = int $mode->{param};

    # it's nan. it compares false to everything, so it would pass every check
    # below, and then no one could join. checking eq 'nan' isn't enough: since
    # perl 5.22 it stringifies as NaN, and before that it was whatever the C
    # library printed (nan, -nan, 1.#IND...).
    return if $mode->{param} != $mode->{param};

    $mode->{param} = $MAX if $mode->{param} > $MAX;

    # it's negative.
    return if $mode->{param} <= 0;

    return 1;
}

sub on_user_can_join {
    my ($user, $event, $channel) = @_;
    return unless $channel->is_mode('limit');
    return if 1 + scalar $channel->users <= $channel->mode_parameter('limit');
    return if $channel->user_has_invite($user);
    $event->{error_reply} = [ ERR_CHANNELISFULL => $channel->name ];
    $event->stop('channel_full');
}

$mod
