# Frontend

Shows on your matrix the pictures that another program sends to LedFx.

```{note}
LedFx's own page sends none, so with this effect alone the light stays dark. The BG Visualiser, whose
picture it showed, was on [the page of LedFx 2](../../guide/page_of_ledfx_2.md).
```

## Set it up

1. Give your matrix the effect **Frontend**. It stays dark for now.
2. Start a program that [sends pictures](../../apis/websocket.md#send-pictures). The
   [example in Python](../../developer/websocket_client_examples.md#send-pictures-to-the-lights) sends a
   moving bar.

## Good to know

- **The size needn't fit.** LedFx fits each picture to your matrix, so it needn't be larger than that.
- **When the program stops**, the matrix keeps the last picture.
- **One program at a time.** With several, the matrix shows the first one that sent a picture.
  Three seconds after that one stops, another can take over.
