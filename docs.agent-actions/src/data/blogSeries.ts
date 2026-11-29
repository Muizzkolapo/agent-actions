// A blog post joins a series with `series: <id>` and `series_part: <n>` in its front matter.
// A part with no permalink is listed as not yet published.

export type SeriesPart = {
  part: number;
  title: string;
  permalink?: string;
  status?: string;
};

export type BlogSeries = {
  title: string;
  kicker: string;
  lede: string;
  parts: SeriesPart[];
};

export const blogSeries: Record<string, BlogSeries> = {
  'task-decomposition': {
    title: 'Task Decomposition',
    kicker: 'A series in four parts',
    lede:
      'Why and how to decompose LLM work into narrow steps, so that each step runs on the lowest-cost model that does it well, and how agac runs those steps like a data pipeline.',
    parts: [
      {
        part: 1,
        title: 'Why and how to decompose a job, so that lower-cost and local models can do it',
        permalink: '/blog/task-decomposition/why-decompose',
      },
      {
        part: 2,
        title: 'Inside agac, from one record to the model and back',
        permalink: '/blog/task-decomposition/inside-agac',
      },
      {
        part: 3,
        title: 'Six patterns for setting step boundaries',
        permalink: '/blog/task-decomposition/six-patterns',
      },
      {part: 4, title: 'How we measured it', status: 'being written'},
    ],
  },
};

export function seriesOf(frontMatter: Record<string, unknown>): {
  series: BlogSeries;
  part: number;
} | null {
  const id = frontMatter.series;
  const part = frontMatter.series_part;
  if (typeof id !== 'string' || typeof part !== 'number') {
    return null;
  }
  const series = blogSeries[id];
  return series ? {series, part} : null;
}
