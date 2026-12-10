// How the Create picker groups module types, with one line about what each prints.
// Types not listed here (new ones) go in "More", with their registry description.

export const MODULE_GROUPS = [
  { title: 'Every day', types: ['weather', 'astronomy', 'calendar', 'quotes', 'wotd', 'history', 'journal_prompts'] },
  { title: 'Puzzles & games', types: ['sudoku', 'crossword', 'wordsearch', 'maze', 'adventure'] },
  { title: 'News & messages', types: ['rss', 'news', 'email', 'slack'] },
  { title: 'Make your own', types: ['text', 'image', 'qrcode'] },
  { title: 'For tinkerers', types: ['webhook', 'print_webhook', 'system_monitor'] },
];

export const MODULE_TAGLINES = {
  weather: 'Now, today and the next five days',
  astronomy: 'Sunrise, sunset and the moon',
  calendar: 'Your Google, Apple or Outlook events',
  quotes: 'A hand-picked quote',
  wotd: 'A word, its meaning and origin',
  history: 'Firsts and inventions on today’s date',
  journal_prompts: 'A question to write about',
  sudoku: 'Easy, medium or hard',
  crossword: 'Answers upside down at the bottom',
  wordsearch: 'A themed grid of hidden words',
  maze: 'Solve it with a pencil',
  adventure: 'Choose your path with the dial',
  rss: 'Stories from news sites, no key needed',
  news: 'Top headlines with a NewsAPI key',
  email: 'Your unread emails',
  slack: 'DMs sent to your bot',
  text: 'A note or checklist',
  image: 'A photo or picture',
  qrcode: 'A link, your Wi-Fi or a contact',
  webhook: 'Fetch a web address and print the answer',
  print_webhook: 'Let apps and scripts send prints',
  system_monitor: 'Network, storage and temperature',
};

/** [{ title, types: [typeDef, …] }] in picker order; empty groups are left out. */
export const groupModuleTypes = (moduleTypes) => {
  const byId = Object.fromEntries(moduleTypes.map((type) => [type.id, type]));
  const placed = new Set();
  const groups = MODULE_GROUPS.map((group) => ({
    title: group.title,
    types: group.types
      .filter((id) => byId[id])
      .map((id) => {
        placed.add(id);
        return byId[id];
      }),
  }));
  const rest = moduleTypes.filter((type) => !placed.has(type.id)).sort((a, b) => a.label.localeCompare(b.label));
  if (rest.length) groups.push({ title: 'More', types: rest });
  return groups.filter((group) => group.types.length);
};
