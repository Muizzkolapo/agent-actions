import React, {type ReactNode} from 'react';
import clsx from 'clsx';
import Link from '@docusaurus/Link';
import type {BlogSeries} from '@site/src/data/blogSeries';

export default function BlogSeriesList({
  series,
  current,
}: {
  series: BlogSeries;
  current?: number;
}): ReactNode {
  return (
    <ol className="agac-series" aria-label={`${series.title}: all parts`}>
      {series.parts.map((p) => {
        const label = (
          <>
            <b>Part {p.part}</b>
            <span>
              {p.title}
              {p.status ? ` (${p.status})` : ''}
            </span>
          </>
        );
        const isCurrent = p.part === current;
        return (
          <li key={p.part} className={clsx(!p.permalink && 'agac-series--wip')}>
            {p.permalink && !isCurrent ? (
              <Link to={p.permalink}>{label}</Link>
            ) : (
              <div
                className={clsx(isCurrent && 'agac-series--current')}
                aria-current={isCurrent ? 'page' : undefined}>
                {label}
              </div>
            )}
          </li>
        );
      })}
    </ol>
  );
}
