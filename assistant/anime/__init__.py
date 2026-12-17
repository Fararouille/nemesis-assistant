"""Anime player backend (anime-sama.to catalogue + stream resolution)."""

from .anime import (AnimeError, anime_seasons, en_episode_url, en_subtitles,
                    get_episodes, pick_mirror, recommend_anime, resolve_first,
                    resolve_stream, search_anime, ytsearch_url)

__all__ = ["AnimeError", "anime_seasons", "en_episode_url", "en_subtitles",
           "get_episodes", "pick_mirror", "recommend_anime", "resolve_first",
           "resolve_stream", "search_anime", "ytsearch_url"]