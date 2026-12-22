/** How often LedFx was reached. What failed without an answer is out of date after the next time. */
export const connection = $state({ times: 0 });
