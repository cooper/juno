# Copyright (c) 2009-16, Mitchell Cooper
#
# @name:            "ircd::utils"
# @package:         "utils"
# @description:     "provides convenience and utility functions"
# @version:         ircd->VERSION
#
# @no_bless
# @preserve_sym
#
# @author.name:     "Mitchell Cooper"
# @author.website:  "https://github.com/cooper"
#
package utils;

use warnings;
use strict;
use 5.010;
use utf8;

use Scalar::Util 'blessed';

our ($api, $mod);

# fetch a configuration file.
sub conf { ($ircd::conf or return)->get(@_) }

# store something in the database.
sub db_store {
    my ($block, $key, $value) = @_;
    return $ircd::conf->store($block, $key, $value);
}

# log and exit.
sub fatal {
    my $line = shift;
    my $sub = (caller 1)[3];
    L(($sub ? "$sub(): " : q..).$line);
    exit(shift() ? 0 : 1);
}

# remove a prefixing colon.
sub col {
    my $string = shift;
    my $ref = \substr($string, 0, 1);
    $$ref = '' if $$ref eq ':';
    return $string;
}

# remove all prefixing colons.
sub cols {
    my $string = shift;
    $string =~ s/^:*//;
    return $string;
}

# find an object by it's id (server, user) or channel name.
sub global_lookup {
    return unless pool->can('lookup_server');
    my $id = shift;
    my $server = $::pool->lookup_server($id);
    my $user   = $::pool->lookup_user($id);
    my $chan   = $::pool->lookup_channel($id);
    return $server || $user || $chan;
}

# remove leading and trailing whitespace.
sub trim {
    my $string = shift;
    $string =~ s/\s+$//;
    $string =~ s/^\s+//;
    return $string;
}

# return list without string duplicates.
sub simplify {
    my %h = map { $_ => 1 } @_;
    keys %h;
}

# convert array or hash ref to list or empty list if not ref.
sub ref_to_list {
    my $ref = shift;
    return defined $ref ? ($ref) : () if !ref $ref;
    if (ref $ref eq 'ARRAY') { return @$ref }
    if (ref $ref eq 'HASH')  { return %$ref }
    return ();
}

sub safe_arrayref {
    my $ref = shift;
    return [] if !ref $ref || ref $ref ne 'ARRAY';
    return $ref;
}

# check if a nickname is valid.
sub validnick {
    my ($str, $ignore_resv) = @_;
    my $limit = conf('limit', 'nick');
    length $str or return;

    # check if it's reserved.
    unless ($ignore_resv) {
        return if $::pool && $::pool->nick_resv_matches($str);
    }

    # too long, too short, or invalid characters.
    return if (
        length $str < 1         or
        length $str > $limit    or
        $str !~ m/^[A-Za-z_`\-^\|\\\{}\[\]][A-Za-z_0-9`\-^\|\\\{}\[\]]*$/
    );

    return 1;
}

# check if an ident is valid.
sub validident {
    # charybdis@55abcbb20aeabcf2e878a9c65c9697210dd10079/src/match.c
    # the (?#) is a regex comment that fixes syntax highlighting screwups caused by ` :)
    return shift() =~ m/^(~?)([A-Za-z0-9]{1})([A-Za-z0-9\-\.\[\\\]\^_(?#)`\{\|\}~]*)$/;
}

# check if a channel name is valid.
sub validchan {
    my ($name, $ignore_resv) = @_;
    length $name or return;

    # check if it's reserved.
    unless ($ignore_resv) {
        return if $::pool && $::pool->chan_resv($name);
    }

    # too long, wrong prefix, or invalid characters
    return if length $name > conf('limit', 'channelname');
    return unless substr($name, 0, 1) eq '#';
    return unless validchan_chars($name);

    return 1;
}

# check if a channel name has none of the characters which are never allowed
# in channel names. RFC 2812 forbids NUL, BEL, CR, LF, space and comma. tab,
# vertical tab and form feed are forbidden too: the message parser splits
# parameters on any whitespace, so another juno server would read a name with
# one of them as a different channel.
#
# unlike validchan(), this checks only the characters, not the prefix or the
# local limits (RESVs and length), so it is also used for channel names from
# other servers.
#
sub validchan_chars {
    my $name = shift;
    return length $name && $name !~ m/[\x00\x07\r\n ,\t\x0B\f]/;
}

sub irc_lc {
    my ($name, $map) = @_;
    $map ||= $::casemapping;

    # rfc1459
    # A-Z   -> a-z
    # []    -> {}
    # \     -> |
    # ~     -> ^
    if ($map eq 'rfc1459') {
        $name =~ tr/A-Z[]\\~/a-z{}|^/;
    }

    # "strict" rfc1459
    # A-Z   -> a-z
    # []    -> {}
    # \     -> |
    elsif ($map eq 'strict-rfc1459') {
        $name =~ tr/A-Z[]\\/a-z{}|/;
    }

    # unicode lc rules
    elsif ($map eq 'utf8') {
        use utf8;
        $name = lc $name;
    }

    # ascii lc rules
    elsif ($map eq 'ascii') {
        $name =~ tr/A-Z/a-z/;
    }

    # default is rfc1459
    else {
        $name =~ tr/A-Z[]\\~/a-z{}|^/;
    }

    return $name;
}

# match a list.
sub match {
    my ($what, @list) = @_;
    return $::pool->user_match($what, @list) if $::pool && blessed $what;
    return irc_match($what, @list);
}

# basic matcher. true if $what matches any of the masks in @list, where * is
# any run of characters (even none) and ? is exactly one. both sides are
# compared under the server's casemapping.
sub irc_match {
    my ($what, @list) = (irc_lc(shift), @_);
    return scalar grep { _mask_match($what, irc_lc($_)) } @list;
}

# match one string against one mask. this walks both once, going back only to
# the most recent *, so the time it takes is bounded by the two lengths
# multiplied. (a regex built from the mask can take exponentially long when
# the mask has several *.)
sub _mask_match {
    my ($str, $mask) = @_;
    return $str eq $mask if $mask !~ m/[*?]/;
    $mask =~ s/\*+/*/g;
    my ($s_len, $m_len) = (length $str, length $mask);
    my ($s, $m, $star, $resume) = (0, 0, -1, 0);
    while ($s < $s_len) {
        my $c = $m < $m_len ? substr($mask, $m, 1) : '';

        # a *. remember it and try matching nothing with it first.
        if ($c eq '*') {
            $star   = $m++;
            $resume = $s;
        }

        # this character matches.
        elsif ($c eq '?' || length $c && $c eq substr($str, $s, 1)) {
            $s++;
            $m++;
        }

        # it doesn't. let the last * take one more character.
        elsif ($star >= 0) {
            $m = $star + 1;
            $s = ++$resume;
        }

        else {
            return;
        }
    }

    # the string is used up. whatever is left of the mask must be a *.
    $m++ if $m < $m_len && substr($mask, $m, 1) eq '*';
    return $m == $m_len;
}

# convert mask to pretty
sub pretty_mask_parts {
    my $str = shift;
    return unless defined $str;
    $str =~ s/\*{2,}/*/g;
    my (@mask, $r);

    # no nickname provided, but ident and hostname were
    if ($str !~ /!/ and $str =~ /@/) {
        $r       = $str;
        $mask[0] = '*';
    }

    # nickname and possibly ident provided
    else {
        ($mask[0], $r) = split /!/, $str, 2;
    }

    # anything left over is ident and hostname
    if (defined $r) {
        $r =~ s/!//g;
        @mask[1..2] = split /@/, $r, 2;
    }

    # if there's a dot in the nickname and
    # no hostname or ident, assume it's a hostname
    if ($mask[0] =~ m/\./ && !length $mask[1] && !length $mask[2]) {
        @mask = (undef, undef, $mask[0]);
    }

    # replace empty spots with *
    $mask[2] =~ s/@//g if defined $mask[2];
    for (0..2) { $mask[$_] = '*' unless defined $mask[$_] }

    return @mask;
}

sub pretty_mask {
    my @mask = &pretty_mask_parts;
    return "$mask[0]!$mask[1]\@$mask[2]";
}

# format time for IRC.
sub irc_time {
    my $time = shift;
    return POSIX::strftime('%a %b %d %Y at %H:%M:%S %Z', localtime $time);
}

# IRC-safe IP address.
sub safe_ip {
    my $ip = shift;
    return $ip unless substr($ip, 0, 1) eq ':';
    return "0$ip";
}

# chop a string to its limit as the config says.
sub cut_to_limit {
    my ($limit, $string) = (conf('limit', shift), shift);
    return cut_to_length($limit, $string);
}

# chop a string to a specified limit.
sub cut_to_length {
    my ($limit, $string) = @_;
    return $string unless defined $limit;
    return $string if length $string <= $limit;
    $string = substr $string, 0, $limit;

    # don't leave part of a UTF-8 character at the end.
    if (!utf8::is_utf8($string) && $string =~ m/([\xC0-\xF7])([\x80-\xBF]*)\z/) {
        my $need = ord $1 >= 0xF0 ? 3 : ord $1 >= 0xE0 ? 2 : 1;
        substr($string, -1 - length $2) = '' if length $2 < $need;
    }

    return $string;
}

our %crypts = (
    sha1   => [ 'Digest::SHA', 'sha1_hex'   ],
    sha224 => [ 'Digest::SHA', 'sha224_hex' ],
    sha256 => [ 'Digest::SHA', 'sha256_hex' ],
    sha384 => [ 'Digest::SHA', 'sha384_hex' ],
    sha512 => [ 'Digest::SHA', 'sha512_hex' ],
    md5    => [ 'Digest::MD5', 'md5_hex'    ],
    none   => [ __PACKAGE__,   '_none'      ]
);

sub _none { shift }

# encrypt something.
sub crypt {
    my ($what, $crypt, $salt) = @_;
    $salt //= '';

    # no such crypt.
    if (!defined $crypts{$crypt}) {
        L("Crypt error: Unknown crypt $crypt!");
        return;
    }

    # load if it isn't loaded.
    my ($package, $function) = @{ $crypts{$crypt} };
    ircd::load_or_reload($package, 0);

    # call the function.
    if (my $code = $package->can($function)) {
        return $code->($salt.$what);
    }

    # couldn't find the function.
    L("Crypt error: $package cannot $function!");
    return;

}

# true if a password given by a client matches one from the configuration,
# whose 'encryption' is $crypt. 'argon2id' and 'pbkdf2' mean a salted hash
# from hash_password() (bin/mkpasswd makes them); anything else is in %crypts.
sub check_password {
    my ($given, $stored, $crypt) = @_;
    return if !defined $given || !defined $stored || !defined $crypt;
    return verify_password($stored, $given)
        if $crypt eq 'argon2id' || $crypt eq 'pbkdf2';
    my $got = utils::crypt($given, $crypt);
    return if !defined $got;
    return length $got == length $stored && ($got ^ $stored) !~ m/[^\0]/;
}

# a password hash as a PHC string. Argon2id if Crypt::Argon2 is installed,
# otherwise PBKDF2-HMAC-SHA256.
sub hash_password {
    my $password = shift;
    my $salt = random_bytes(16);
    if (eval { require Crypt::Argon2; 1 }) {
        return Crypt::Argon2::argon2id_pass($password, $salt, 3, '64M', 1, 32);
    }
    require MIME::Base64;
    my $i = 600_000;
    my $dk = _pbkdf2($password, $salt, $i);
    my ($s64, $d64) =
        map { (my $b = MIME::Base64::encode_base64($_, '')) =~ s/=+$//; $b }
        $salt, $dk;
    return "\$pbkdf2-sha256\$i=$i\$$s64\$$d64";
}

# true if the password matches a hash from hash_password().
sub verify_password {
    my ($hash, $password) = @_;
    if ($hash =~ m/^\$argon2id\$/) {
        return if !eval { require Crypt::Argon2; 1 };
        return Crypt::Argon2::argon2id_verify($hash, $password);
    }
    my ($i, $s64, $d64) =
        $hash =~ m/^\$pbkdf2-sha256\$i=(\d+)\$([^\$]+)\$([^\$]+)$/ or return;
    require MIME::Base64;
    my $want = MIME::Base64::decode_base64($d64);
    my $got  = _pbkdf2($password, MIME::Base64::decode_base64($s64), $i);
    return length $got == length $want && ($got ^ $want) !~ m/[^\0]/;
}

# PBKDF2-HMAC-SHA256 (RFC 8018), one 32-byte block.
sub _pbkdf2 {
    my ($password, $salt, $i) = @_;
    require Digest::SHA;
    my $u = Digest::SHA::hmac_sha256($salt.pack('N', 1), $password);
    my $dk = $u;
    for (2 .. $i) {
        $u = Digest::SHA::hmac_sha256($u, $password);
        $dk ^= $u;
    }
    return $dk;
}

sub random_bytes {
    my $n = shift;
    open my $fh, '<:raw', '/dev/urandom' or die "can't open /dev/urandom: $!\n";
    read($fh, my $bytes, $n) == $n or die "can't read /dev/urandom\n";
    close $fh;
    return $bytes;
}

# alphabet notation to integer.
sub a2n {
    my $n = 0;
    $n = $n * 26 + $_ for map { ord($_) & 0x1F } split //, shift;
    return $n;
}

# integer to alphabet notation.
sub n2a {
    my $n = shift;
    my @a;
    while ($n > 0) {
        my $rem = ($n - 1) % 26;
        unshift @a, $rem || 0;
        $n = $n / 26;
        $n = int($n) == $n ? $n - 1 : int($n);
    }
    return join '', map chr(ord('a') + $_), @a;
}

# arrayref of keys and values -> hash.
sub keys_values {
    my ($keys, $values) = @_;
    return unless ref $keys eq 'ARRAY' && ref $values eq 'ARRAY';
    my %hash;
    while (@$keys || @$values) {
        my ($key, $value) = (shift @$keys, shift @$values);
        $hash{$key} = $value;
    }
    return (%hash);
}

my %multi = (
    'y' => 31536000,    # year
    'M' => 2592000,     # month (30 days)
    'd' => 86400,       # day
    'h' => 3600,        # hour
    'm' => 60,          # minute
    's' => 1            # second
);

# string -> seconds
sub string_to_seconds {
    my $str = shift;
    my ($current, $total) = ('', 0);
    for my $char (split //, $str) {

        # multiplier.
        if ($multi{$char}) {
            return undef unless length $current; # no number

            $total += $current * $multi{$char};
            $current = '';
            next;
        }

        return undef if $char =~ m/\D/;
        $current .= $char;
    }

    # number with no multiplier is seconds.
    return $total || (length $current ? $current : 0);

}

# time prettifiers
sub pretty_time     { scalar localtime shift }
sub pretty_duration {
    my $secs = shift;
    if ($secs >= 365*24*60*60) { return sprintf '%.1fy', $secs/(365*24*60*60) }
    elsif ($secs >= 24*60*60)  { return sprintf '%.1fd', $secs/(24*60*60) }
    elsif ($secs >= 60*60)     { return sprintf '%.1fh', $secs/(60*60) }
    elsif ($secs >= 60)        { return sprintf '%.1fm', $secs/(60) }
    return sprintf '%.1fs', $secs;
}

# fetch variable.
sub v {
    my $h = \%::v;
    while (scalar @_ != 1) { $h = $h->{ +shift } }
    return $h->{ +shift };
}

# set variable.
sub set_v ($$) {
    my ($key, $value) = @_;
    $::v{$key} = $value;
}

# send a notice to opers.
sub notice {
    return unless pool->can('fire_oper_notice') && $::pool;
    my @caller = ref $_[0] eq 'ARRAY' ? @{+shift} : caller 1;

    # if the first arg is not a user object, inject undef.
    if ($_[0] && (!blessed $_[0] || !$_[0]->isa('user'))) {
        unshift @_, undef;
    }

    # fire it.
    my ($amnt, $key, $str) = $::pool->fire_oper_notice(@_);
    return if !$key || !$str;

    # log it.
    return if !$api || !ircd->can('_L');
    my $obj = $api->package_to_module($caller[0]) || $ircd::mod or return;
    ircd::_L($obj, 'info', \@caller, "$key: $str");

    return $str;
}

# send a notice that propagates.
sub gnotice {

    # first arg might be a user.
    my ($to_user, $flag);
    my $first = $_[0];
    if ($first && blessed $first && $first->isa('user')) {
        $to_user = shift;
    }
    $flag = shift;

    my $message = notice([caller 1], $to_user, $flag, @_);
    broadcast(snotice => $ircd::me, $flag, $message, $to_user);
    return $message;
}

# forward something to all uplinks
sub broadcast {
    my $command = shift;
    my $me = $ircd::me or return;
    foreach ($me->children) {
        next unless $_->{i_sent_burst};
        $_->forward($command => @_);
    }
    return 1;
}

# convert a string list of channels to channel objects.
# e.g. "#a,#b,#c"
# nonexistent channels are ignored
sub channel_str_to_list {
    my $ch_name_list = shift;
    my @names = split /,/, $ch_name_list;
    if (my $limit = shift) {
        @names = @names[0 .. $limit - 1];
    }
    return grep defined, map $::pool->lookup_channel($_), @names;
}

# if the provided address is IPv4 already, returns it.
# if it's IPv6, checks for an embeded IPv6 address and
# returns either that or the unaltered IPv6 address.
sub embedded_ipv4 {
    my $ipvq = shift;
    my $ipv4 = (split /:/, $ipvq)[-1] or return $ipvq;
    return $ipv4 if valid_ipv4($ipv4);
    return $ipvq;
}

# check if IP address string looks like ipv6.
# fancy, right?
sub looks_like_ipv6 {
    my $ip = shift;
    return $ip =~ m/:/;
}

# check if an IP address string is valid IPv4.
sub valid_ipv4 {
    my $ip = shift;

    # only digits and dots allowed
    return unless $ip =~ m/^[\d\.]+$/;

    # quads
    my $n = () = $ip =~ /\./g;
    return if $n != 3;

    # must not have empty sections, start or end with dot
    return if $ip =~ m/(^\.)|\.\.|(\.$)/;

    # check each quad
    foreach (split /\./, $ip) {
        return if $_ < 0;
        return if $_ > 256;
    }

    return 1;
}

sub fnv {
    my ($string) = @_;
    my $h = 0x811c9dc5;
    foreach my $c (split //, $string) {
        $h ^= ord($c);
        $h += ($h << 1) + ($h << 4) + ($h << 7) + ($h << 8) + ($h << 24);
        $h &= 0xffffffff;
    }
    return $h;
}

sub import {
    my $this_package = shift;
    my $package = caller;
    no strict 'refs';
    *{$package.'::'.$_} = *{$this_package.'::'.$_} foreach @_;
}


# utils must have its own L() because it is loaded before anything else.
*L = \&ircd::L;
*D = \&ircd::D;

$mod
