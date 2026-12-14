requires 'IO::Async';
requires 'IO::Async::SSL';
requires 'IO::Socket::IP';
requires 'Socket::GetAddrInfo';
requires 'JSON';
requires 'JSON::XS';
requires 'DBD::SQLite';
requires 'Heap::Fibonacci';
requires 'Net::LDAP';

# Argon2id password hashes for Account; without it, PBKDF2-SHA256 is used.
# Optional because it doesn't build against macOS's own perl without help
# (see .forgejo/workflows/ci.yml), so it's installed by name there
recommends 'Crypt::Argon2';
