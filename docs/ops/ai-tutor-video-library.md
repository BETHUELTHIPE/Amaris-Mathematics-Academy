# AI Tutor private video library

Django searches the student's own ready video library before paging. Originals
remain in a separate section. Calendar filtering and display use
Africa/Johannesburg. Both freeform whiteboard and verified correction videos
can be found and watched by the owner.

Students cannot delete generated videos: there is no dashboard action, no
student DELETE handler, and no staging web-role grant to delete these S3 objects.
The search and playback release uses the existing private storage layout, with
no data movement or lifecycle changes. Production remains subject to the
existing AI Tutor release and provider acceptance gates.
