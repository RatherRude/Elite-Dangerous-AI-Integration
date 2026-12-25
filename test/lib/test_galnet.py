from unittest.mock import Mock

import pytest

from src.lib import Database, Galnet
from src.lib.actions import actions_web
from src.lib.Event import GameEvent
from src.lib.projections import galnet


def article(uuid, title, body, day=18):
    return {'id': uuid, 'attributes': {'title': title, 'body': {'value': body},
            'published_at': f'2024-12-{day}T23:59:59Z', 'field_galnet_date': f'{day} DEC 3310'}}


def page(*articles, more=False):
    response = Mock()
    links = {'next': {'href': '?page%5Boffset%5D=50'}} if more else {}
    response.json.return_value = {'data': articles, 'links': links}
    return response


first = article('a', 'Titan Cocijo destroyed', 'The Federation celebrates.')
second = article('b', 'Sol liberated', 'Titan Cocijo fell.', 17)


@pytest.fixture
def feed(monkeypatch, tmp_path):
    monkeypatch.setattr(Database, 'get_db_path', lambda: str(tmp_path / 'test.db'))
    get = Mock()
    monkeypatch.setattr(Galnet.requests.Session, 'get', get)
    return get


def test_loadgame_sync(feed, monkeypatch):
    projection = galnet.Galnet()
    monkeypatch.setattr(galnet, 'time', lambda: 1735689600)  # 2025-01-01 UTC
    feed.side_effect = [page(first, more=True), page(second),
                        page(first, article('c', 'Aftermath', 'Sol')), page(first)]

    def load(hour, historic=False):
        event = GameEvent(content={'event': 'LoadGame', 'timestamp': f'2025-01-01T{hour:02}:00:00Z'}, historic=historic)
        projection.on_event(event, {})
        if projection._worker:
            projection._worker.join(timeout=5)
        return projection.process_timer()

    assert load(0, historic=True) == []
    feed.assert_not_called()
    projection.start_initial_fetch()
    assert projection._worker is not None
    projection._worker.join(timeout=5)
    assert projection.process_timer() == []
    assert projection.state.article_count == 2
    assert feed.call_args.kwargs['params']['page[offset]'] == 50
    projection.start_initial_fetch()
    assert projection._worker is None
    assert load(0) == []
    assert feed.call_count == 2
    events = load(1)
    assert feed.call_args.kwargs['params']['filter[date][condition][value]'] == projection.state.latest_published_at
    assert [event.content for event in events] == [{'event': 'GalnetNewsAvailable', 'count': 1,
        'articles': [{'id': 3, 'title': 'Aftermath', 'date': '18 DEC 3310'}]}]
    assert load(12) == []
    assert feed.call_count == 4


def test_interrupted_refresh(feed):
    feed.side_effect = [page(second), page(first, more=True), TimeoutError(), page(first, second)]
    latest, last_id, _, _ = Galnet.sync_articles(0, 0)
    with pytest.raises(TimeoutError):
        Galnet.sync_articles(latest, last_id)
    _, _, count, news = Galnet.sync_articles(latest, last_id)
    assert count == 2
    assert [item['title'] for item in news] == ['Titan Cocijo destroyed']


def test_search_and_summary_sources(feed, monkeypatch):
    feed.return_value = page(first, second)
    Galnet.sync_articles(0, 0)
    search = Galnet.search_articles
    terms = {'keywords': ['TITAN Cocijo'], 'sort': 'relevance'}
    assert search(terms)[1][0]['id'] == 1
    assert search(dict(terms, search_in='content'))[1][0]['id'] == 2
    assert search(dict(terms, date_from='3310-12-18', date_to='2024-12-18'))[0] == 1
    assert search({'keywords': ['Cocijo', 'Federation'], 'match': 'all'})[0] == 1
    assert search({'keywords': ['Sol', 'Cocijo'], 'limit': 1, 'offset': 1})[1][0]['id'] == 2
    model = Mock()
    model.generate.return_value = ('{"summary":"Sol liberated", "source_ids":[1,2,99]}', [], None)
    monkeypatch.setattr(actions_web, 'llm_model', model)
    result = actions_web.get_galnet_news({'query': 'Details?', 'article_ids': [2]}, {})
    assert result == {'summary': 'Sol liberated', 'sources': [{'id': 2, 'title': 'Sol liberated',
                      'date': '17 DEC 3310'}], 'articles_found': 1, 'articles_processed': 1}
    assert actions_web.get_galnet_news({'query': 'Details?', 'article_ids': [99]}, {})['articles_found'] == 0
    model.generate.assert_called_once()
    feed.assert_called_once()
