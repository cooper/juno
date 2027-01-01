# Copyright (c) 2009-16, Mitchell Cooper
#
# @name:            "Core::OperNotices"
# @package:         "M::Core::OperNotices"
# @description:     "the core set of oper notices"
#
# @depends.bases+   'OperNotices'
#
# @author.name:     "Mitchell Cooper"
# @author.website:  "https://github.com/cooper"
#
package M::Core::OperNotices;

use warnings;
use strict;
use 5.010;

our ($api, $mod, $me);

our %oper_notices = (

    # connections
    new_connection          => '%s (%d) {%s}',
    connection_terminated   => '%s (%s): %s',
    connection_invalid      => '%s: %s',

    # users
    new_user                => '%s [%s] {%s}',
    user_quit               => '%s [%s] from %s (%s)',
    user_opered             => '%s gained flags on %s: %s',
    user_opered_account     => '%s opered as %s by logging in to account %s',
    user_deopered           => '%s is no longer an IRC operator',
    user_killed             => '%s killed by %s (%s)',
    user_nick_change        => '%s is now known as %s',
    user_part_all           => '%s parted all channels: %s',
    user_mask_change        => '%s switched from (%s@%s) to (%s@%s)',
    user_identifier_taken   => '%s introduced %s with UID %s, which is already taken by %s',
    user_saved              => '%s was spared in the midst of a nick collision (was %s)',
    user_logged_in          => '%s is now logged in as %s',
    user_logged_out         => '%s logged out (was %s)',
    user_mode_unknown       => 'Attempted to set %s, but this mode is not defined on %s; ignored',

    # channels
    channel_join            => '%s joined %s',
    channel_part            => '%s parted %s (%s)',
    channel_kick            => '%s was kicked from %s by %s (%s)',
    channel_mode_unknown    => 'Attempted to set %s, but this mode is not defined on %s; ignored',

    # servers
    new_server              => '%s ircd = %s, proto = %s [%s] parent: %s',
    server_closing          => 'Received SQUIT from %s; dropping link (%s)',
    server_quit             => '%s quit from parent %s (%s)',
    server_burst            => '%s is bursting information',
    server_endburst         => '%s finished burst, %d seconds elapsed',
    connect                 => '%s issued CONNECT for %s to %s',
    connect_attempt         => '%s (%s) on port %d (Attempt %d)',
    connect_cancel          => '%s canceled auto connect for %s',
    connect_fail            => 'Can\'t connect to %s: %s',
    connect_success         => 'Connection established to %s',
    squit                   => '%s issued SQUIT for %s from %s',
    server_reintroduced     => '%s attempted to introduce %s which already exists',
    server_identifier_taken => '%s attempted to introduce %s as SID %d, which is already taken by %s',
    server_not_responding   => '%s has not replied to ping for %d seconds',
    server_protocol_warning => '%s %s',
    server_protocol_error   => '%s %s; dropping link',
    server_relay_insecure   => 'Not relaying %s over %s: the link does not use TLS',

    # miscellaneous
    oper_message            => 'From %s: %s',
    perl_warning            => '%s',
    exception               => '%s',
    rehash                  => '%s is rehashing the server',
    rehash_fail             => 'Configuration error: %s',
    rehash_success          => 'Server configuration rehashed successfully'

);

$mod
