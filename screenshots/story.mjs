/**
 * Whether Storybook is through with the story of the page: loaded, rendered and
 * its play function run. It runs in the page, so it uses nothing from outside
 * itself. A Storybook that does not tell its phase is not waited for.
 */
export const isStoryDone = () => {
  const phase =
    /** @type {{ __STORYBOOK_PREVIEW__?: { currentRender?: { phase?: string } } }} */ (globalThis)
      .__STORYBOOK_PREVIEW__?.currentRender?.phase;

  return ![
    "preparing",
    "loading",
    "rendering",
    "playing",
    "played",
    "completing",
  ].includes(phase ?? "");
};
