export type Film = {
  film_id: string;
  title: string;
  genre: string;
  synopsis: string;
  runtime_minutes: number;
  video_url?: string | null;
  saved?: boolean;
  position_seconds?: number;
};

export type FilmPreferences = { description: string; genre: string; maxMinutes: number };
export const emptyFilmPreferences: FilmPreferences = { description: '', genre: '', maxMinutes: 0 };

const filler = new Set('minh toi ban muon thich tim goi chu de phim bo xem toi nay nhung mot the loai khoang phut duoi tren toi da khong va hoac ve co cho trong voi nhu'.split(' '));
const phrases = [
  ['hai huoc', 'vui nhon', 'vui ve', 'hai'],
  ['gia dinh', 'cha me', 'anh em'],
  ['hoc duong', 'truong hoc', 'tuoi tre'],
  ['bi an', 'bi mat', 'ky bi'],
  ['trinh tham', 'dieu tra', 'pha an'],
  ['lang man', 'tinh yeu', 'tinh cam'],
];

export function searchable(value: string) {
  return value.normalize('NFD').replace(/[\u0300-\u036f]/g, '').toLowerCase().replace(/đ/g, 'd').replace(/[^a-z0-9]+/g, ' ').trim();
}

export function filmGenres(film: Film) {
  return (film.genre || '').split('/').map(value => value.trim()).filter(Boolean);
}

function containsPhrase(text: string, phrase: string) {
  return ` ${text} `.includes(` ${phrase} `);
}

export function recommendFilms(films: Film[], preferences: FilmPreferences) {
  let description = searchable(preferences.description);
  const duration = /\b(duoi|toi da|khong qua) (\d{1,3}) phut\b/.exec(description);
  const statedLimit = duration ? Number(duration[2]) - Number(duration[1] === 'duoi') : Infinity;
  const limit = Math.min(preferences.maxMinutes || Infinity, statedLimit);
  if (duration) description = description.replace(duration[0], '');

  const excluded = new Set<string>();
  const genres = new Set(films.flatMap(filmGenres).map(searchable));
  for (const genre of [...genres].sort((a, b) => b.length - a.length)) {
    const negation = new RegExp(`\\b(?:khong(?: (?:thich|xem|muon xem|co))?|tranh|bo qua) ${genre}\\b`);
    if (negation.test(description)) {
      excluded.add(genre);
      description = description.replace(negation, '');
    }
  }

  const words = description.split(/\s+/).filter(word => word.length >= 2 && !filler.has(word) && !/^\d+$/.test(word));
  const requestedPhrases = [...genres].filter(genre => containsPhrase(description, genre));
  const concepts = [
    ...requestedPhrases.map(genre => [genre]),
    ...phrases.filter(group => group.some(phrase => containsPhrase(description, phrase))),
  ];
  const documents = films.map(film => {
    const tags = filmGenres(film);
    const title = searchable(film.title);
    const synopsis = searchable(film.synopsis || '');
    const metadata = searchable(tags.join(' '));
    return { film, tags, title, synopsis, metadata, text: [title, synopsis, metadata].join(' ') };
  });
  const terms = [...new Set(words)].filter(word => !concepts.some(group => group.some(phrase => containsPhrase(phrase, word))));
  const weights = terms.map(term => {
    const count = documents.filter(doc => containsPhrase(doc.text, term)).length;
    return { term, weight: 1 + Math.log((documents.length + 1) / (count + 1)) };
  });
  const hasText = words.length > 0 || concepts.length > 0;

  return documents.flatMap(({ film, tags, title, synopsis, metadata, text }) => {
    if (preferences.genre && !tags.includes(preferences.genre)) return [];
    if (tags.some(tag => excluded.has(searchable(tag)))) return [];
    const minutes = Number(film.runtime_minutes);
    if (limit < Infinity && (minutes <= 0 || !minutes || minutes > limit)) return [];

    const topic = concepts.some(group => group.some(phrase => containsPhrase(text, phrase)));
    const tagsMatch = requestedPhrases.some(phrase => containsPhrase(metadata, phrase));
    const matchingWords = weights.filter(({ term }) => containsPhrase(text, term));
    const exactTitle = title && containsPhrase(description, title);
    if (hasText && !topic && !matchingWords.length && !exactTitle) return [];
    if (!hasText && !preferences.genre && limit === Infinity && !excluded.size) return [];

    const score = matchingWords.reduce((sum, { term, weight }) => sum + weight * (containsPhrase(title, term) ? 2 : 1), 0)
      + Number(topic) * 5 + Number(tagsMatch) * 3 + Number(Boolean(exactTitle)) * 12;
    const reasons: string[] = [];
    if (preferences.genre || tagsMatch) reasons.push(`Thể loại phù hợp: ${tags.join(' / ')}`);
    if (exactTitle) reasons.push('Trùng tên phim bạn nhập');
    else if (topic || matchingWords.some(({ term }) => containsPhrase(synopsis, term))) reasons.push('Có chủ đề tương ứng trong danh mục');
    else if (matchingWords.length) reasons.push('Có từ khóa tương ứng trong danh mục');
    if (limit < Infinity) reasons.push(`${minutes} phút`);
    if (!reasons.length && excluded.size) reasons.push('Nằm ngoài các thể loại bạn muốn tránh');
    return [{ film, score, reasons }];
  }).sort((a, b) => b.score - a.score || a.film.title.localeCompare(b.film.title, 'vi')).slice(0, 6);
}
