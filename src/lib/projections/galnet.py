from datetime import datetime
from threading import Thread
from time import time

from pydantic import BaseModel

from ..Event import Event, GameEvent, ProjectedEvent
from ..EventManager import Projection
from ..Galnet import sync_articles
from ..Logger import log


class GalnetState(BaseModel):
    last_successful_fetch: int = 0
    latest_published_at: int = 0
    last_article_id: int = 0
    article_count: int = 0
    initial_fetch_complete: bool = False


class Galnet(Projection[GalnetState]):
    StateModel = GalnetState

    def __init__(self):
        super().__init__()
        self._worker: Thread | None = None
        self._result: tuple[GalnetState, list[dict]] | None = None

    def process(self, event: Event):
        # Journal replay must not start network requests. Only committed live
        # events reach on_event via the event manager's side-effect hook.
        pass

    def start_initial_fetch(self):
        if not self.state.initial_fetch_complete:
            self._start_sync()

    def on_event(self, event: Event, projected_states):
        if not isinstance(event, GameEvent) or event.historic or event.content.get('event') != 'LoadGame':
            return
        loaded = datetime.fromisoformat(event.content.get('timestamp') or event.timestamp).timestamp()
        if self.state.initial_fetch_complete and loaded - self.state.last_successful_fetch < 3600:
            return
        self._start_sync()

    def _start_sync(self):
        if self._worker is not None:
            return
        since = self.state.latest_published_at if self.state.initial_fetch_complete else 0
        self._worker = Thread(target=self._sync, args=(since, self.state.last_article_id),
                              name='GalnetSync', daemon=True)
        self._worker.start()

    def _sync(self, since: int, last_id: int):
        try:
            latest, highest_id, count, news = sync_articles(since, last_id)
            self._result = GalnetState(last_successful_fetch=int(time()), latest_published_at=latest,
                                       last_article_id=highest_id, article_count=count,
                                       initial_fetch_complete=True), news
        except Exception as exc:
            log('error', 'GalNet synchronization failed:', exc)

    def process_timer(self):
        if self._worker is None or self._worker.is_alive():
            return []
        self._worker = None
        if self._result is None:
            return []
        self.state, news = self._result
        self._result = None
        if news:
            return [ProjectedEvent(content={'event': 'GalnetNewsAvailable', 'count': len(news), 'articles': news})]
        return []
