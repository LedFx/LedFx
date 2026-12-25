# Gradient extraction

LedFx makes gradients of the colors of a picture: for the cover of the track that plays,
and for clients that offer a picture's colors. The code is
`ledfx/utilities/gradient_extraction.py`, and `extract_gradient_metadata()` is the way
in.

Each picture gets three gradients (`linear-gradient(…)`, as gradient settings take):

- `led_safe`: the colors as they are in the picture.
- `led_punchy`: stronger colors.
- `led_max`: the strongest and brightest.

Clients get them from `GET /api/v2/images/gradients` and with
[what is playing](../apis/now_playing.md). In v1 they are in the entries of
`GET /api/assets`, `/api/assets_fixed` and `/api/cache/images`, as `gradients`.

## Where it runs and what is kept

The colors are worked out once for each picture and kept:

| Picture | Worked out | Kept in | Until |
|---|---|---|---|
| the user's | when v1 lists the pictures, or v2 is asked for the gradients | `assets/.asset_metadata_cache.json` | the file is replaced (`_file_version` in `ledfx/assets.py`) |
| built-in | the same | `cache/.asset_metadata_cache.json` | the same |
| from the web | as it is downloaded (`ImageCache.put`) | `cache/images/metadata.json` | the picture leaves the [cache](../apis/cache.md) or is refreshed |
| cover of the track | as it arrives (`NowPlayingService.prepare_artwork`) | memory | the next cover |

The paths are in LedFx's config folder. Thumbnails in the image cache have no gradients.

A picture of a megapixel takes most of a second. So never call
`extract_gradient_metadata()` on the event loop. The routes for pictures use
`AssetWork.decode`: see [the threading model](threading_model.md#examples-to-follow).

:::{warning}
What is kept outlives a change of the code. `extraction_version` is stored with each
result, but nothing reads it. To see a change, delete the two
`.asset_metadata_cache.json` files, and refresh the pictures from the web
(`POST /api/v2/image-cache/refresh`).
:::

## From the picture to the gradient

1. **Fewer pixels.** Colors are counted on the nearest pixels of a copy of at most
   `SAMPLED_PIXELS`, in the picture's own shape. That can give other colors than
   counting every pixel, as good on average. The copy isn't blended, because that makes
   colors the picture doesn't have. Of an animation, only the first frame counts.
2. **Only what can be seen.** A transparent pixel has a color too, which nobody sees. A
   pixel counts, and then in full, if it is at least half as opaque as the most opaque
   ones (the 95th percentile of the pixels that aren't wholly transparent, so that a few
   opaque ones don't decide for a faint picture). Weighing it by its opacity wouldn't
   do: with a dominant background, every other color gets the same room in the gradient,
   however rare it is. A picture that is wholly transparent gives black.
3. **The background.** The first pass takes 12 colors from the whole picture. If one of
   them, whatever color it is, covers at least half of it
   (`BACKGROUND_CLUSTER_THRESHOLD`), it is the background.
4. **The other colors.** The second pass takes 9 colors. If there is a background, it
   leaves the dark pixels out, so that a dark one doesn't use the colors up. If that
   leaves fewer than 5 colors, those of the first pass are used, without the
   background.
5. **Stops**, by `build_gradient_stops()`.

After each pass, colors that look alike are merged (`_deduplicate_colors`). For colors
the hue counts most, and for grays the brightness, as a gray has no real hue. If fewer
than `DEDUP_MIN_COLORS` are left, those that differ most are taken from the colors
before the merge.

### With and without a background

- **With a background** (`interleaved`), the gradient goes back to it between the
  others: background, color, background, color, background. Each color has the same
  room, however rare it is, and is flat for 40% of that. Otherwise the background would
  leave the others hardly any LEDs.
- **Without** (`weighted`), each color has room by how much of the picture it covers,
  with a short blend to the next (`BLEND_FRAC`).

A plain picture is all background: one color, in two stops.

## LED correction

`apply_led_correction()` makes the colors of `led_punchy` and `led_max`, with
`LED_PUNCHY_CONFIG` and `LED_MAX_CONFIG`. Both move the saturation toward full. What
the numbers don't say:

- A color that is nearly white becomes pure white. `WHITE_REPLACE_MIN_V` keeps light
  grays out of this.
- Grays get no more saturation: they would take on a color.
- `led_max` brightens darker colors, but not those that are nearly black. A black
  background has to stay black.
- `gamma_blend` mixes in a brighter copy of the color (the power 1/2.2). It does not
  correct for the gamma of the LEDs.

The background is corrected like the other colors.

## What clients see of it

`gradients.metadata` in v1's answers (`GradientFacts`) says how the gradients were made.
Mind these:

- `background_color` and `background_frequency` are of the most frequent color, also when
  `has_dominant_background` is false.
- `pattern` is `interleaved`, `weighted`, or `fallback` for a picture that can't be read.
- `extracted_color_count` is 0 for a plain picture.

`GET /api/v2/images/gradients` gives only the three gradients and `background_color`.

A picture that can't be read is no exception: `extract_gradient_metadata()` logs a
warning and returns three plain gray gradients. v1 passes them on. v2 answers 422
instead.

## Adding a variant

Besides the correction, the keys of the variants are in:

- `PictureGradients`, `_extract_gradient_metadata_from_image` and
  `_gradient_fallback_metadata`;
- the `variant` setting of what is playing (`ledfx/configuration/models.py`), and its
  labels (`ledfx/configuration/labels.py`);
- the v2 models `PictureColors` (`ledfx/api/v2/models/images.py`) and
  `GradientVariant`, the cover's gradients and the labels of `variant`
  (`ledfx/api/v2/models/now_playing.py`).

Results that were kept before don't have the new key, and `PictureColors.of` fails on
them. So LedFx has to work those out again. v1 is frozen, and its answers would show the
new key too.
