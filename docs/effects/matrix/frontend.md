# Frontend

Shows on your matrix what the BG Visualiser draws in your browser.

```{note}
The BG Visualiser is only in the [classic page](../../guide/classic_page.md), at `/classic/`. The names
here are from that page.
```

## Set it up

1. Give your matrix the effect **Frontend**. It stays dark for now.
2. Open the classic page and its **Settings**. Tick **Expert Mode** and **Beta Mode** at the top: without
   both, the next step has no such switch.
3. Open **Features** and switch on **BG Visualiser**. Its picture fills the background of the page.
4. Switch on **BG Visualiser to Frontend Effect** below it. Now the matrix shows the picture.

![The switches of the BG Visualiser on the classic page](../../_static/effects/matrix/frontend/frontend2.png)

- **Capture Resolution** is the size of the picture that the browser sends. LedFx fits it to your
  matrix, so it needn't be larger than that.
- **Capture FPS** is how many pictures a second it sends.
- **Show Debug Preview** shows on the page what it sends.

## Good to know

- **Keep the page in front.** Browsers stop drawing a page that is in a hidden tab or minimized, and
  the matrix then keeps the last picture.
- **One browser at a time.** With several open, the matrix shows the first one that sent a picture.
  Three seconds after that one stops, another can take over.
