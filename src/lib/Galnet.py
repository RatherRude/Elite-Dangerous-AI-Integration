from contextlib import closing, contextmanager
from datetime import date, datetime
from typing import Any
from urllib.parse import parse_qs, urlsplit

import requests

from .Database import ConnectionProvider, sanitize_fts5_query


URL = 'https://cms.zaonce.net/en-GB/jsonapi/node/galnet_article'


@contextmanager
def archive():
    with closing(ConnectionProvider()) as provider:
        db = provider.get_connection()
        db.execute('''CREATE TABLE IF NOT EXISTS galnet_articles (
            id INTEGER PRIMARY KEY, uuid TEXT UNIQUE NOT NULL, published_at INTEGER NOT NULL,
            galnet_date TEXT NOT NULL, title TEXT NOT NULL, content TEXT NOT NULL)''')
        db.execute('''CREATE VIRTUAL TABLE IF NOT EXISTS galnet_fts USING fts5(
            title, content, content='galnet_articles', content_rowid='id')''')
        yield db


def sync_articles(since: int, last_id: int):
    params: dict[str, Any] = {'sort': 'published_at,id', 'page[limit]': 50, 'page[offset]': 0}
    with archive() as db, requests.Session() as session:
        if since and db.execute('SELECT 1 FROM galnet_articles LIMIT 1').fetchone():
            params.update({'filter[date][condition][path]': 'published_at',
                           'filter[date][condition][operator]': '>=',
                           'filter[date][condition][value]': since})
        else:
            since = 0
        while True:
            response = session.get(URL, params=params, timeout=30)
            response.raise_for_status()
            page = response.json()
            articles = page['data']
            with db:
                for article in articles:
                    a = article['attributes']
                    published = int(datetime.fromisoformat(a['published_at']).timestamp())
                    text = (a['title'], a['body']['value'])
                    row = db.execute('''INSERT INTO galnet_articles
                        (uuid, published_at, galnet_date, title, content) VALUES (?, ?, ?, ?, ?)
                        ON CONFLICT(uuid) DO NOTHING RETURNING id''',
                        (article['id'], published, a['field_galnet_date'], *text)).fetchone()
                    if row:
                        db.execute('INSERT INTO galnet_fts(rowid,title,content) VALUES (?,?,?)', (*row, *text))
            next_page = page.get('links', {}).get('next')
            if not next_page:
                break
            offset = int(parse_qs(urlsplit(next_page['href']).query)['page[offset]'][0])
            if offset <= params['page[offset]']:
                raise ValueError('Invalid GalNet continuation offset')
            params['page[offset]'] = offset

        latest, highest_id, count = db.execute(
            'SELECT max(published_at), max(id), count(*) FROM galnet_articles').fetchone()
        if not count:
            raise ValueError('Empty GalNet archive')
        # Include committed pages from an interrupted refresh since the last checkpoint.
        news = []
        if since:
            news = [dict(id=i, date=d, title=t) for i, d, t in db.execute(
                'SELECT id, galnet_date, title FROM galnet_articles WHERE id > ? ORDER BY published_at DESC, id',
                (last_id,))]
        return latest, highest_id, count, news


def _earth_date(value: str) -> str:
    year = int(value[:4])
    if year >= 3000:
        value = str(year - 1286) + value[4:]
    return date.fromisoformat(value).isoformat()


def search_articles(options: dict[str, Any]):
    filters = []
    args = []
    source = 'galnet_articles a'
    order = 'a.published_at DESC, a.id'
    if options.get('sort') == 'oldest':
        order = 'a.published_at, a.id'
    phrases = [sanitize_fts5_query(k.strip()) for k in options.get('keywords', []) if k.strip()]
    if phrases:
        source += ' JOIN galnet_fts ON galnet_fts.rowid = a.id'
        field = {'title': 'title:', 'content': 'content:', 'both': ''}[options.get('search_in', 'both')]
        joiner = ' AND ' if options.get('match') == 'all' else ' OR '
        filters.append('galnet_fts MATCH ?')
        args.append(field + '(' + joiner.join(phrases) + ')')
        if options.get('sort') == 'relevance':
            order = 'bm25(galnet_fts, 5, 1), ' + order
    for key, op in [('date_from', '>='), ('date_to', '<=')]:
        if options.get(key):
            filters.append(f"date(a.published_at, 'unixepoch') {op} ?")
            args.append(_earth_date(options[key]))
    if ids := options.get('article_ids'):
        filters.append('a.id IN (' + ','.join('?' for _ in ids) + ')')
        args.extend(ids)
    if filters:
        source += ' WHERE ' + ' AND '.join(filters)
    limit = min(30, max(1, int(options.get('limit', 10))))
    offset = max(0, int(options.get('offset', 0)))
    with archive() as db:
        total = db.execute('SELECT count(*) FROM ' + source, args).fetchone()[0]
        rows = db.execute(f'''SELECT a.id, a.galnet_date, a.title, a.content FROM {source}
                              ORDER BY {order} LIMIT ? OFFSET ?''', (*args, limit, offset))
        return total, [dict(id=i, date=d, title=t, content=c) for i, d, t, c in rows]
