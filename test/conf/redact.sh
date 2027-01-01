# draft/message-redaction (cases/redact.py): REDACT, allowed for four seconds
# after a message so that a test can wait the window out.
modules all Redact
conf all "[ redact ]
    window = 4"
