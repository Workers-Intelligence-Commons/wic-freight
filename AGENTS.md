# wic-freight

The freight runs the code a request sends on a snapshot of a depot, in a
sandbox, and delivers what that code writes on a dock. It is a service:
other programs reach it only over HTTP, as `openapi.yaml` describes, and it
reaches the depot and the dock the same way. It knows nothing of what the
code does.

`docs/freight.md` is its contract. Load the skill `freight` before changing
its code.
