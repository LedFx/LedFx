# Digital Rain

Lines that fall down a matrix, each with a bright head and a tail that gets darker, like the code
in the film The Matrix. They fall faster with the music.

![Green lines that fall](../../_static/effects/matrix/digitalrain/default.webp)

## Settings

- **Gradient**: each line has one of its colors, by chance. The color also decides what the line does.
  Those from the start of the gradient fall slowest and follow the bass. Those in the middle follow
  the mids. Those from its end fall fastest and follow the highs.
- **Lines** is how many there can be at once, for each LED across the matrix. **New lines per second**
  is how soon the matrix is full.
- **Shortest time to fall (seconds)** is for the fastest lines in silence. The others take up to ten
  times as long.
- **Reactivity** is how much faster the sound makes them. At 0 they keep their speed.
- **Fade speed of a beat**, under **Advanced**: lower lets the lines stay fast for longer after a beat.

## Presets

| Preset | What you see |
|---|---|
| **Default** | Thin green lines with long tails |
| **Matrix Fat** | Fewer green lines with shorter tails. They are wider too, if the matrix is 50 LEDs across or more |
| **Matrix Tint** | Green and orange lines |
| **rainbow** | Wide lines in all colors |
| **RGB** | Red, green and blue lines |
| **snowfield** | Very wide lines from black to white, which cover most of the matrix |
