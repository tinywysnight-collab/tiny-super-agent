# Where invitation feedback appears

## Context

The success message currently appears inside the dialog and disappears when it closes. The user may also navigate away while an invitation is in flight.

## Decisions

Use the server response to decide when to close the dialog. Show the existing bilingual confirmation, including the invited username, in the originating thread. Show errors in the form and retain the input so the user can correct it. Apply an asynchronous response only to the invitation UI that issued the request.
