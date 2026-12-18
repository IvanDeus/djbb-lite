from django.conf import settings
from django.db import models

from . import avatars


class Section(models.Model):
    """A collapsible group of posts on the index. Staff create and order them; a post without a
    section is still shown, under Uncategorized, so deleting a section never deletes its posts."""

    name = models.CharField(max_length=150)
    position = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ('position', 'id')

    def __str__(self):
        return self.name


class Post(models.Model):
    title = models.CharField(max_length=200)
    body = models.TextField()
    author = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    section = models.ForeignKey(
        Section,
        related_name='posts',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
    )
    created_at = models.DateTimeField(auto_now_add=True)


class Comment(models.Model):
    PER_PAGE = 10

    post = models.ForeignKey(Post, related_name='comments', on_delete=models.CASCADE)
    author = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    body = models.TextField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        # Oldest reply first, and `id` breaks a tie: `created_at` is the only stamp a comment has, so
        # a pair written in the same instant would otherwise move across a page boundary between two
        # looks. Every comment list on the board reads this ordering - the thread, the staff list, the
        # inline under a post - which is the point of putting it here rather than in each query.
        ordering = ('created_at', 'id')


class Thank(models.Model):
    """One writer's thanks on one post. The unique pair is the rule: a writer can thank a post
    once, and the toggle view takes the row back when the same writer clicks again."""

    post = models.ForeignKey(Post, related_name='thanks', on_delete=models.CASCADE)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, related_name='thanks_given', on_delete=models.CASCADE)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=('post', 'user'), name='unique_thank_per_user_post'),
        ]


class Profile(models.Model):
    """One row per user, holding the avatar the board renders. The post_save receiver creates it
    with the same rotation the migration backfilled, so an account never appears without a picture."""

    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='profile')
    avatar = models.CharField(max_length=255)

    def __str__(self):
        return self.user.username

    @property
    def avatar_url(self):
        return avatars.avatar_url(self.avatar)

    @property
    def picked_preset(self):
        """The preset to preselect, or an empty string when an upload holds the picture."""
        return self.avatar if self.avatar in avatars.AVATAR_PRESETS else ''

    @property
    def has_uploaded_avatar(self):
        return bool(avatars.AVATAR_UPLOAD.match(self.avatar))

    def set_avatar(self, preset, image):
        """Point this user at their picked preset, or at the resized copy of their upload when one
        came in - an upload always wins over the radio button it was submitted with.

        The picture reached here already encoded, so nothing can leave this row pointing at an
        avatar that was never written.
        """
        avatar = avatars.upload_name(self.user_id, image) if image else preset
        previous = self.avatar

        if avatar != previous:
            self.avatar = avatar
            self.save(update_fields=['avatar'])

        if image:
            avatars.write(avatar, image)

        if avatar != previous:
            avatars.forget(previous)
