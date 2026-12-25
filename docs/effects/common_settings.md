# Common Settings

Settings that appear in all effects unless specifically disabled and hidden where not applicable

## All

Settings in both 1d Strip and 2d Matrix effects.

### Brightness

How bright all that the effect shows is, from 0 to 100%. At 50% it is half as bright

### Background color

Is mixed into the picture, and shows alone where the effect draws nothing. Black is no background. On a matrix, **Background mode** can keep it out of what the effect draws.

### Background brightness

How bright the background color is, from 0 to 100%.

### Color speed (`gradient_roll`)

In effects that use a gradient. Shifts the gradient a little further every frame, range 0 to 10. 0 holds it still.

### Extra color speed with the bass (`gradient_roll_bass`)

In audio reactive effects that have Color speed. Rolls the gradient faster while the bass is loud, range 0 to 10. 0 (default) ignores the music, 1 rolls up to twice as fast, 10 up to eleven times as fast. It does nothing while Color speed is 0.

## 1d Strip Only

Common settings specific to 1d strip effects.

### Blur

Amount to blur the effect, range 0 to 10

### Turn around (`flip`)

Will swap the left to right order of the effect render

### Mirror

Mirrors the effect render about the center point

## 2d Matrix Only

Common settings specific to 2d Matrix effects.

### Flip horizontal

Swaps left and right.

### Flip vertical

Swaps top and bottom.

### Rotate

90 degree rotation of the rendered matrix effect. 0 = Normal, 1 = 90 Degrees, 2 = 180 Degrees, 3 = 270 Degrees.

## Advanced

Settings under the advanced switch are hidden unless enabled

### Show the frame rate (`diag`)

Shows how fast LedFx draws the effect, and writes it to the log, too.

See [The frame rate of an effect](../troubleshoot/network.md#the-frame-rate-of-an-effect) for more details.

### Background mode

Currently only implemented for 2d matrix effects. Some effects where background mode is not practical or applicable have all background controls default and hidden.

The `background_mode` setting controls how an effect composes a configured background color with the effect's generated pixels.

Choices
- `additive` (default) — the background color is added to the effect pixels. This brightens pixels by component-wise addition and is useful for tinting or subtly brightening the effect.
- `overwrite` — the background color is filled into the render space at the beginning of each frame and the effect overwritten on top. There is no alpha blending.
