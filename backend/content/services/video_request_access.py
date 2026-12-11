"""Shared database-side playback rule for student status and operational reporting."""

from content.models import VideoRequest


def playback_is_enabled(item: VideoRequest) -> bool:
    """The database-side release gate, not a storage probe or playback event."""
    return bool(
        item.status == VideoRequest.Status.READY
        and item.gateway_verified_at
        and item.amount > 0
        and item.video_external_id.strip()
        and item.video_provider in VideoRequest.VideoProvider.values
    )
