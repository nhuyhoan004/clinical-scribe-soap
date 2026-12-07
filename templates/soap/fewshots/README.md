# SOAP few-shot catalog

Each JSON file in this directory is a prompt reference with the same
`example_id` / `input` / `output` contract used by the specialty templates.
Only approved ACI `train` and `valid` examples belong here; benchmark test
cases must never be copied into this catalog.

The runtime treats every example as untrusted presentation guidance. Current
encounter facts and their source spans remain the only source of clinical
claims in generated SOAP notes.
