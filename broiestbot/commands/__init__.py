"""Construct responses to bot commands from third-party APIs."""

from typing import Optional

from .activity import seen_user, yappers
from .afterdark import close_redgifs_client, fetch_redgifs_gif, get_redgifs_gif
from .apiusage import api_usage
from .chatstats import chat_wrapped, tldr_recap
from .combat import boxing_card, fighter_lookup, mma_card
from .definitions import (
    create_wiki_preview,
    get_english_definition,
    get_english_translation,
    get_urban_definition,
    wiki_summary,
)
from .embeds import create_instagram_preview
from .f1 import f1_grand_prix
from .footy import (
    aafk_league_table_standings,
    all_leagues_golden_boot,
    epl_golden_boot,
    epl_recent_transfers,
    fetch_aafk_fixture_data,
    fetch_fox_fixtures,
    footy_all_upcoming_fixtures,
    footy_live_fixtures,
    footy_live_odds,
    footy_stats_for_live_fixtures,
    footy_team_lineups,
    footy_today_fixtures_odds,
    footy_upcoming_fixtures,
    get_today_footy_odds_for_league,
    league_table_standings,
    mls_standings,
    my_predictions,
    predict_fixture,
    prediction_leaderboard,
    today_upcoming_fixtures,
)
from .images import (
    fetch_latest_image_from_gcs_bucket,
    fetch_random_image_from_gcs_bucket,
    gcs_count_images_in_bucket,
    giphy_image_search,
    klipy_image_search,
    random_image,
    spam_random_images_from_gcs_bucket,
    subreddit_image,
)
from .llm import ask_llm, generate_llm_response
from .lyrics import get_song_lyrics
from .markets import get_crypto_chart, get_crypto_price, get_stock, get_top_crypto
from .misc import (
    blaze_time_remaining,
    covid_cases_usa,
    nontent_time_remaining,
    send_text_message,
    time_until_wayne,
)
from .mlb import today_phillies_games
from .movies import find_imdb_movie, find_movie, streaming_service_show
from .nba import live_nba_games, nba_standings, upcoming_nba_games
from .nfl import (
    fetch_sleeper_matchups,
    get_live_nfl_game_summaries,
    get_today_nfl_games,
)
from .odds import get_odds
from .olympics import get_summer_olympic_medals, get_winter_olympic_medals
from .playstation import (
    get_psn_game_trophies,
    get_psn_online_friends,
    get_titles_with_stats,
)
from .polls import (
    bach_gang_counter,
    change_or_stay_vote,
    close_change_poll,
    completed_poll_results,
    get_live_poll_results,
    tovala_counter,
)
from .previews import generate_link_preview, generate_twitter_preview
from .reminders import (
    create_reminder,
    format_reminder,
    pop_due_reminders,
)
from .sumo import today_sumo_matches, upcoming_sumo_matches
from .television import next_tv_episode
from .tuner import get_current_show, tuner
from .usage import command_usage

# from .video import search_youtube_for_video
from .video import (
    generate_youtube_video_preview,
    get_all_live_twitch_streams,
    search_youtube_video,
)
from .weather import get_current_weather


def basic_message(message: Optional[str]) -> Optional[str]:
    """Send basic text message to room."""
    return message
