# The classic page

LedFx 3.0.0 has a new page, and this guide is about that one. The page before it, the
classic page, is still there.

- **You have LedFx 3**: the classic page is at `/classic/`, such as
  <http://localhost:8888/classic/>. **Settings** has a link to it, at the end. Both pages
  show the same lights, so you can go back and forth. In Home Assistant, open LedFx's own
  address with its port: inside Home Assistant the classic page stays blank.
- **You have a release of LedFx 2**: you have only the classic page. Its guide is the
  [guide of LedFx 2.2.1](https://docs.ledfx.app/en/v2.2.1/).

Only the classic page has:

- the Spotify player, MIDI controllers and gamepads
- the sound of another device's browser (web audio)
- the BG Visualiser, whose picture the [Frontend](../effects/matrix/frontend.md) effect shows
- the frame picker of the [Keybeat](../howto/keybeat.md) effect

## Your browser is too old for the new page

The new page needs Chrome or Edge 111, Firefox 128, Safari 16.4, or a newer version of them.
On an iPhone or iPad, that is iOS 16.4 or iPadOS 16.4. In an older browser that can't show it, you
find a link to the classic page, which works there. On an old tablet on the wall, keep `/classic/` as its
start page.

## Colors look pale on the classic page

Its **Frontend Brightness Boost** makes dark colors brighter in the previews, and paler
with it. It changes nothing on your lights. Set it to 0 under **Settings**, with the
**Pixel Graphs** button. The new page doesn't have this setting.

## You still see the classic page after the update

LedFx 2 didn't say how long a browser may keep its page, so yours may show it for some
days from what it kept. Reload the page (**F5**, or pull it down on a phone) and the new one is there.
