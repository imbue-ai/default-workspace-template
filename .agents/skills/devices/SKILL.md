---
name: devices
description: List the user's devices (desktops) and route Studio requests to specific ones. Use when it matters which devices the user has, or which device a request to the Studio goes to.
metadata:
  author: imbue
---

# Devices

## Instructions

Use this skill when you need to know which devices (desktops) the user has,
or when you need to control which device a request to the Studio goes to.


## Listing devices

Call `latchkey curl http://latchkey-self.invalid/devices`. The response looks like this:

    {"devices": [{"device_id": "...", "hostname": "...", "last_seen_at": "..."}, ...],
     "announcement_interval_seconds": 30}

Devices are listed most recently seen first, including ones that are currently
offline or asleep. A connected device checks in every
`announcement_interval_seconds`, so a device whose `last_seen_at` is much older
than that is probably not reachable.

An empty list means no desktop is connected to this workspace. See "When there
is no desktop" below.


## Routing requests with X-Latchkey-Device

Requests to the Studio (sending notifications, accessing files, requesting
permissions, and other calls under `/minds-api-proxy`, `/permissions` and
`/permission-requests`) accept an optional `X-Latchkey-Device` header. Its value
can be:

- `*`, to send the request to every known device, including offline ones;
- a single device ID, to send the request only to that device;
- a comma-separated list of device IDs, to send it to each of them (unknown IDs
  are ignored).

If the header is omitted, the request goes to the most recently seen device.
Unknown device IDs, or no known device at all, result in a 503 response.
Requests to third-party services ignore the header. For a local workspace,
there is only one device and the header has no effect.

A permission request is the exception: it is kept for the user when no device
is connected, so filing one needs no device. On a permission request for a
device's own feature (its files, a command on it) the header says which device
the request is for. Take the ID from `/devices`: a request for an ID no device
has is shown to nobody. Send the header on every permission request, with the
device's ID or `*`: one filed without it may be shown on every device or only
on the most recently seen one.

A read of `/permissions/self` without the header may be answered with the
workspace's grants for third-party services alone, and with no device
connected. To read what a device shares with you, send the header with that
device's ID.

If the request is routed to more than one device, the response has the
`X-Latchkey-Multiple-Desktops-Matched: true` header and its body has this form:

    {"responses": [{"device_id", "hostname", "status", "content_type", "body"}, ...]}

`body` holds each device's raw response body as a string. A device that could
not be reached has an `error` field instead of `content_type` and `body`.
If the request ends up going to a single device, that device's response is
returned unchanged, without the header.


## When there is no desktop

A request that needs a desktop (a notification, the user's files, a command on
their computer) is answered `503` with `No desktop has announced itself to this
machine` when none is connected. The user may only be using Imbue Studio in a
browser, with no desktop app at all, so this is not something to wait out or
retry. Tell the user once, in plain words, that this needs the Imbue Studio
desktop app running on their computer, and do not call a feature that needs a
desktop again in the same conversation unless the user says the app is now
running. Everything that does not need their computer still works.
