# Frontend

On your matrix, shows the pictures that another program sends to LedFx.

```{note}
LedFx's own page doesn't send any, so with this effect alone the light stays dark. The BG Visualiser, whose
picture it used to show, was on LedFx 2's page: see [Coming from LedFx 2](../../guide/coming_from_ledfx_2.md).
```

## Set it up

1. Give your matrix the **Frontend** effect. It stays dark for now.
2. Start a program that [sends pictures](../../apis/websocket.md#send-pictures). The
   [Python example](../../developer/websocket_client_examples.md#send-pictures-to-the-lights) sends a
   moving bar.

## Good to know

- **The size doesn't have to match.** LedFx scales each picture to fit your matrix, so it doesn't need to be any larger.
- **When the program stops**, the matrix keeps showing the last picture.
- **One program at a time.** If several are sending, the matrix shows the one that sent a picture first.
  Three seconds after that one stops, another can take over.
