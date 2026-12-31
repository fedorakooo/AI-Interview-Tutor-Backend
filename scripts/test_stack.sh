redact() {
  sed -E \
    -e 's/-----BEGIN.*-----END[^-]*-----/[redacted key]/g' \
    -e '/-----BEGIN/,/-----END/c\[redacted key]' \
    -e 's/eyJ[A-Za-z0-9_-]+(\.[A-Za-z0-9_-]+)*/[redacted token]/g' \
    -e 's/([Bb]earer )[^[:space:]"]+/\1[redacted]/g' \
    -e 's#(/(workspace-)?invitations/)[^/ ?"]+#\1[redacted]#g' \
    -e 's#(://[^:/ ]+:)[^@/ ]+@#\1[redacted]@#g' \
    -e 's/[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(\.[A-Za-z0-9-]+)+/[redacted email]/g'
}

# Development keys from the repository; the stack is disposable and not reachable from outside.
PUBLIC_KEY="$(tr -d '\r' < tests/fixtures/dev_rsa_public.pem)"
PRIVATE_KEY="$(tr -d '\r' < tests/fixtures/dev_rsa_private.pem)"
export PUBLIC_KEY PRIVATE_KEY
