import io
import re
import shutil
import tempfile
from datetime import timedelta
from pathlib import Path

from django.contrib.auth.models import User
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from PIL import Image

from . import avatars
from .models import Comment, Post, Profile, Section, Thank

REJECTED = avatars.AVATAR_REJECTED


class AvatarTestCase(TestCase):
    """AVATARS_ROOT is the app's static tree, so a test that forgot to redirect it would write real
    files into a committed folder. Every avatar test runs against a scratch copy instead."""

    def setUp(self):
        super().setUp()
        root = Path(tempfile.mkdtemp(prefix='djbb-avatars-'))
        configuration = override_settings(AVATARS_ROOT=root)
        configuration.enable()
        self.addCleanup(configuration.disable)
        self.addCleanup(shutil.rmtree, root, True)
        self.root = root

    def upload(self, fmt='PNG', mode='RGBA', size=(180, 90), color=(255, 0, 0, 0), name='pic'):
        extension = fmt.lower()
        buffer = io.BytesIO()
        Image.new(mode, size, color).save(buffer, format=fmt)
        return SimpleUploadedFile(f'{name}.{extension}', buffer.getvalue(), content_type=f'image/{extension}')

    def image(self, **kwargs):
        """The form field hands the model an already-encoded picture; tests post the upload itself."""
        return avatars.normalize(self.upload(**kwargs))

    def stored_image(self, user):
        path = self.root / user.profile.avatar
        self.assertTrue(path.exists(), f'{path} was never written')
        return Image.open(path)


class ProfileRowTests(AvatarTestCase):
    def test_every_new_user_gets_the_rotated_preset(self):
        for number in range(4):
            User.objects.create_user(username=f'poet{number}', password='zxc123')

        for user in User.objects.order_by('pk'):
            self.assertEqual(user.profile.avatar, avatars.preset_for_id(user.pk))
            self.assertIn(user.profile.avatar, avatars.AVATAR_PRESETS)

    def test_preset_rotation_is_a_function_of_the_primary_key(self):
        self.assertEqual(list(map(avatars.preset_for_id, range(4, 8))), list(avatars.AVATAR_PRESETS))

    def test_deleting_an_account_takes_its_upload_with_it(self):
        user = User.objects.create_user(username='gone', password='zxc123')
        user.profile.set_avatar('fem-a1.png', self.image())
        path = self.root / user.profile.avatar
        self.assertTrue(path.exists())

        user.delete()

        self.assertFalse(path.exists())


class SignupAvatarTests(AvatarTestCase):
    def signup(self, payload):
        data = {'username': 'poet', 'email': 'poet@example.com', 'password': 'zxc123', 'avatar': 'fem-a1.png'}
        return self.client.post(reverse('signup'), {**data, **payload})

    def test_an_avatar_pick_is_required(self):
        response = self.signup({'avatar': ''})

        self.assertFormError(response.context['form'], 'avatar', 'This field is required.')
        self.assertFalse(User.objects.exists())

    def test_only_the_four_presets_can_ever_be_stored(self):
        response = self.signup({'avatar': '../../etc/passwd'})

        self.assertEqual(response.status_code, 200)
        self.assertIn('Select a valid choice', response.context['form'].errors['avatar'][0])
        self.assertFalse(User.objects.exists())

    def test_the_picked_preset_is_stored_and_an_upload_beats_it(self):
        response = self.signup({'avatar_file': self.upload(fmt='WEBP', mode='RGB', color='navy')})

        self.assertRedirects(response, reverse('post_list'))
        user = User.objects.get(username='poet')
        self.assertEqual(user.profile.avatar, f'uploads/{user.pk}.webp')
        image = self.stored_image(user)
        self.assertEqual(image.size, (avatars.SIDE, avatars.SIDE))
        self.assertEqual(image.format, 'WEBP')

    def test_a_preset_pick_writes_no_file(self):
        self.signup({'avatar': 'male-b1.png'})

        self.assertEqual(User.objects.get(username='poet').profile.avatar, 'male-b1.png')
        self.assertEqual(list(self.root.glob('uploads/*')), [])

    def test_an_upload_is_cropped_to_the_short_side_and_keeps_its_transparency(self):
        self.signup({'avatar_file': self.upload()})

        image = self.stored_image(User.objects.get(username='poet'))
        self.assertEqual(image.size, (avatars.SIDE, avatars.SIDE))
        self.assertEqual(image.mode, 'RGBA')
        self.assertEqual(image.getpixel((50, 50))[3], 0)

    def test_the_upload_keeps_its_own_container(self):
        for fmt, mode, color in (('JPEG', 'RGB', 'white'), ('PNG', 'RGBA', (0, 0, 255, 255))):
            with self.subTest(fmt=fmt):
                User.objects.all().delete()
                self.signup({'avatar_file': self.upload(fmt=fmt, mode=mode, color=color)})

                user = User.objects.get(username='poet')
                self.assertEqual(user.profile.avatar, f'uploads/{user.pk}.{fmt.lower()}')
                self.assertEqual(self.stored_image(user).format, fmt)

    def test_a_file_that_is_not_a_readable_jpg_png_or_webp_is_rejected(self):
        cases = (
            ('text', SimpleUploadedFile('notes.txt', b'No image here.', content_type='text/plain')),
            ('gif', self.upload(fmt='GIF', mode='P', color='red')),
            ('truncated', SimpleUploadedFile('broken.png', b'\x89PNG\r\n\x1a\n', content_type='image/png')),
        )
        for name, upload in cases:
            with self.subTest(name=name):
                response = self.signup({'avatar_file': upload})

                self.assertFormError(response.context['form'], 'avatar_file', REJECTED)
                self.assertFalse(User.objects.exists())
                self.assertEqual(list(self.root.glob('uploads/*')), [])

    def test_a_picture_over_two_megabytes_is_rejected(self):
        huge = SimpleUploadedFile(
            'huge.png', b'\x89PNG\r\n\x1a\n' + b'0' * (avatars.MAX_UPLOAD_BYTES + 1), content_type='image/png'
        )

        response = self.signup({'avatar_file': huge})

        self.assertFormError(response.context['form'], 'avatar_file', 'This picture is larger than 2 MB.')
        self.assertFalse(User.objects.exists())


class ProfilePageTests(AvatarTestCase):
    def setUp(self):
        super().setUp()
        self.user = User.objects.create_user(username='user', password='zxc123')
        self.client.force_login(self.user)

    def submit(self, payload=None, files=None):
        return self.client.post(reverse('profile'), {'avatar': '', **(payload or {}), **(files or {})})

    def test_an_empty_submission_keeps_an_uploaded_avatar(self):
        self.user.profile.set_avatar('fem-a1.png', self.image(fmt='JPEG', mode='RGB', color='white'))
        path = self.root / self.user.profile.avatar

        response = self.submit()

        self.assertRedirects(response, reverse('profile'))
        self.user.profile.refresh_from_db()
        self.assertEqual(self.user.profile.avatar, f'uploads/{self.user.pk}.jpeg')
        self.assertTrue(path.exists())

    def test_picking_a_preset_replaces_the_upload_and_removes_the_file(self):
        self.user.profile.set_avatar('fem-a1.png', self.image())
        path = self.root / self.user.profile.avatar

        self.submit({'avatar': 'male-b2.png'})

        self.user.profile.refresh_from_db()
        self.assertEqual(self.user.profile.avatar, 'male-b2.png')
        self.assertFalse(path.exists())

    def test_an_upload_replaces_the_preset_and_is_named_after_the_user(self):
        self.submit(files={'avatar_file': self.upload()})

        self.user.profile.refresh_from_db()
        self.assertEqual(self.user.profile.avatar, f'uploads/{self.user.pk}.png')

    def test_the_page_preselects_a_stored_preset(self):
        response = self.client.get(reverse('profile'))

        self.assertContains(response, f'value="{self.user.profile.avatar}" checked')

    def test_the_page_shows_the_current_avatar_at_its_full_size(self):
        response = self.client.get(reverse('profile'))

        self.assertContains(
            response,
            f'<img class="avatar-full" src="{self.user.profile.avatar_url}" '
            f'alt="{self.user.username}&#39;s avatar" width="100" height="100">',
        )

    def test_the_page_leaves_the_choice_open_and_admits_an_upload_holds_it_back(self):
        self.user.profile.set_avatar('fem-a1.png', self.image())

        response = self.client.get(reverse('profile'))

        self.assertNotContains(response, 'value="fem-a1.png" checked')
        self.assertContains(response, 'Your uploaded picture is kept unless you pick one of the four above.')

    def test_the_page_requires_a_login(self):
        self.client.logout()

        response = self.client.get(reverse('profile'))

        self.assertRedirects(response, f'{reverse("login")}?next={reverse("profile")}')


NEW_PASSWORD = 'gathering-rosebuds'


class PasswordChangeTests(AvatarTestCase):
    OLD_PASSWORD = 'zxc123'

    def setUp(self):
        super().setUp()
        self.user = User.objects.create_user(username='user', password=self.OLD_PASSWORD)
        self.client.force_login(self.user)

    def change(self, follow=False, **overrides):
        payload = {
            'change_password': '1',
            'old_password': self.OLD_PASSWORD,
            'new_password1': NEW_PASSWORD,
            'new_password2': NEW_PASSWORD,
        }
        return self.client.post(reverse('profile'), {**payload, **overrides}, follow=follow)

    def stored_password_still_works(self):
        self.user.refresh_from_db()
        return self.user.check_password(self.OLD_PASSWORD)

    def test_the_page_offers_both_forms_unbound(self):
        response = self.client.get(reverse('profile'))
        page = response.content.decode()

        self.assertContains(response, 'name="change_password"')
        for name in ('old_password', 'new_password1', 'new_password2'):
            self.assertIn(f'name="{name}"', page)
        self.assertEqual(response.context['password_form'].errors, {})
        self.assertEqual(response.context['form'].errors, {})

    def test_the_current_password_has_to_be_right(self):
        response = self.change(old_password='not-it')

        self.assertEqual(response.status_code, 200)
        self.assertFormError(
            response.context['password_form'],
            'old_password',
            'Your old password was entered incorrectly. Please enter it again.',
        )
        self.assertTrue(self.stored_password_still_works())
        # The avatar form stayed unbound, so the picker still shows what is stored rather than blank.
        self.assertContains(response, f'value="{self.user.profile.avatar}" checked')

    def test_the_two_new_passwords_have_to_match(self):
        response = self.change(new_password2='gathering-rosebuds?')

        self.assertFormError(
            response.context['password_form'], 'new_password2', 'The two password fields didn’t match.'
        )
        self.assertTrue(self.stored_password_still_works())

    def test_a_password_the_validators_refuse_is_refused(self):
        response = self.change(new_password1='12345678', new_password2='12345678')

        self.assertTrue(response.context['password_form'].errors)
        self.assertTrue(self.stored_password_still_works())

    def test_a_change_is_stored_and_the_session_survives_it(self):
        response = self.change()

        # Following the redirect only reaches /profile/ at all because update_session_auth_hash
        # moved the session to the new hash; otherwise this lands on the login page.
        self.assertRedirects(response, reverse('profile'), target_status_code=200)
        self.user.refresh_from_db()
        self.assertTrue(self.user.check_password(NEW_PASSWORD))

    def test_the_board_says_the_change_worked(self):
        self.assertContains(self.change(follow=True), 'Password changed.')

    def test_the_avatar_is_left_out_of_a_password_change(self):
        self.user.profile.set_avatar('fem-a1.png', self.image())
        stored = self.user.profile.avatar

        self.change()

        self.user.profile.refresh_from_db()
        self.assertEqual(self.user.profile.avatar, stored)
        self.assertTrue((self.root / stored).exists())

    def test_saving_the_avatar_leaves_the_password_alone(self):
        self.client.post(reverse('profile'), {'avatar': 'male-b2.png'})

        self.assertTrue(self.stored_password_still_works())
        self.user.profile.refresh_from_db()
        self.assertEqual(self.user.profile.avatar, 'male-b2.png')


class ProfileAdminTests(TestCase):
    def setUp(self):
        super().setUp()
        self.owner = User.objects.create_superuser(username='overseer', email='overseer@example.com', password='thorn-apples-9')
        self.writer = User.objects.create_user(username='donne', email='donne@example.com', password='zxc123')
        self.profile = self.writer.profile
        self.client.force_login(self.owner)

    def test_the_list_shows_name_avatar_and_email_for_every_writer(self):
        response = self.client.get(reverse('admin:board_profile_changelist'))

        self.assertContains(response, 'donne')
        self.assertContains(response, 'donne@example.com')
        self.assertContains(response, f'src="/static/avatars/{self.profile.avatar}"')

    def test_the_detail_page_shows_a_profile_without_offering_to_edit_it(self):
        response = self.client.get(reverse('admin:board_profile_change', args=[self.profile.pk]))

        self.assertContains(response, 'donne@example.com')
        self.assertContains(response, f'src="/static/avatars/{self.profile.avatar}"')
        self.assertContains(response, 'class="readonly"')
        self.assertNotContains(response, 'name="_save"')

    def test_no_route_through_this_admin_writes_anything(self):
        for name, args, payload in (
            ('board_profile_add', [], None),
            ('board_profile_delete', [self.profile.pk], None),
        ):
            with self.subTest(route=name):
                self.assertEqual(self.client.get(reverse(f'admin:{name}', args=args)).status_code, 403)

        forged = self.client.post(
            reverse('admin:board_profile_change', args=[self.profile.pk]), {'email': 'forged@example.com'}
        )
        bulk = self.client.post(
            reverse('admin:board_profile_changelist'),
            {'action': 'delete_selected', 'select_across': '1', '_selected_action': [self.profile.pk]},
        )

        self.assertEqual(forged.status_code, 403)
        self.assertTrue(Profile.objects.filter(pk=self.profile.pk).exists())
        self.writer.refresh_from_db()
        self.assertEqual(self.writer.email, 'donne@example.com')

    def test_a_staff_user_without_the_view_permission_is_turned_away(self):
        User.objects.create_user(username='intern', password='thorn-apples-9', is_staff=True)
        self.client.force_login(User.objects.get(username='intern'))

        self.assertEqual(self.client.get(reverse('admin:board_profile_changelist')).status_code, 403)
        self.assertNotContains(self.client.get(reverse('admin:index')), '/admin/board/profile/')

    def test_anonymous_never_reaches_it(self):
        self.client.logout()

        response = self.client.get(reverse('admin:board_profile_changelist'))

        self.assertRedirects(response, f'/admin/login/?next={reverse("admin:board_profile_changelist")}')


class MissingPostTests(TestCase):
    def test_a_missing_id_answers_in_the_boards_own_voice(self):
        response = self.client.get('/post/1/')

        self.assertEqual(response.status_code, 404)
        self.assertContains(response, 'No such post', status_code=404)
        self.assertContains(response, 'That topic does not exist, or it has been deleted.', status_code=404)

    def test_the_page_hands_the_visitor_back_to_the_board_after_two_seconds(self):
        response = self.client.get('/post/1/')

        self.assertContains(response, '<meta http-equiv="refresh" content="2;url=/">', html=True, status_code=404)
        self.assertContains(response, 'href="/"', status_code=404)

    def test_a_post_deleted_since_the_link_was_made_takes_the_same_route(self):
        author = User.objects.create_user(username='marvell', password='zxc123')
        post = author.post_set.create(title='To His Coy Mistress', body='Had we but world enough.')
        url = reverse('post_detail', args=[post.pk])

        post.delete()

        self.assertContains(self.client.get(url), 'No such post', status_code=404)

    def test_an_id_too_large_for_the_column_counts_as_missing(self):
        self.assertContains(self.client.get('/post/99999999999999999999/'), 'No such post', status_code=404)

    def test_a_post_that_does_exist_still_renders(self):
        author = User.objects.create_user(username='donne', password='zxc123')
        post = author.post_set.create(title='The Annunciation', body='As wise at love thou wentest.')

        response = self.client.get(reverse('post_detail', args=[post.pk]))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'The Annunciation')


class CommentPagingTests(TestCase):
    """Ten replies to a page, oldest first, and the four ends that reach the rest of the thread.

    Every reply is stamped after its own INSERT, because `auto_now_add` takes the instant the row was
    made and nothing else can move it. The stamps are spaced by hand so that the order under test is
    the order written here, not the speed this machine ran the saves at.
    """

    def setUp(self):
        super().setUp()
        self.writer = User.objects.create_user(username='donne', password='zxc123')
        # The reply form is only drawn for a member, and the POST writes their id onto the row.
        self.client.force_login(self.writer)
        self.post = self.writer.post_set.create(title='The Good-Morrow', body='I wonder, by my troth.')
        self.url = reverse('post_detail', args=[self.post.pk])

    def replies(self, count):
        base = timezone.now() - timedelta(hours=2)
        made = [self.post.comments.create(author=self.writer, body=f'reply {n:02d}') for n in range(1, count + 1)]

        for offset, comment in enumerate(made, start=1):
            Comment.objects.filter(pk=comment.pk).update(created_at=base + timedelta(minutes=offset))

        return made

    def bodies(self, url):
        """The reply bodies in the order their rows came out, skipping the post's own body, which the
        article above the thread prints in the same markup."""
        source = ' '.join(self.client.get(url).content.decode().split())

        return [body for body in re.findall(r'<p class="body">([^<]+)</p>', source) if body.startswith('reply ')]

    def test_a_thread_prints_ten_replies_and_the_oldest_come_first(self):
        self.replies(12)
        response = self.client.get(self.url)

        self.assertEqual(len(response.context['comments']), 10)
        self.assertEqual(response.context['comments'].paginator.count, 12)
        self.assertEqual(self.bodies(self.url), [f'reply {n:02d}' for n in range(1, 11)])
        self.assertNotContains(response, 'reply 12')

    def test_the_second_page_holds_the_remainder(self):
        self.replies(12)
        second = f'{self.url}?page=2'

        self.assertEqual(self.bodies(second), ['reply 11', 'reply 12'])
        self.assertContains(self.client.get(second), 'page 2 of 2')

    def test_the_pager_links_are_paths_and_not_addresses(self):
        self.replies(12)

        self.assertContains(self.client.get(self.url), f'href="{self.url}?page=2"')

    def test_a_thread_of_ten_prints_no_pager(self):
        self.replies(10)
        response = self.client.get(self.url)

        self.assertEqual(len(response.context['comments']), 10)
        self.assertNotContains(response, 'class="pager"')

    def test_a_reply_lands_on_the_page_that_holds_it(self):
        self.replies(10)
        response = self.client.post(self.url, {'body': 'an eleventh voice'})

        self.assertEqual(response['Location'], f'{self.url}?page=2')
        self.assertContains(self.client.get(f'{self.url}?page=2'), 'an eleventh voice')

    def test_the_first_reply_lands_on_the_plain_thread_url(self):
        response = self.client.post(self.url, {'body': 'the first voice'})

        self.assertEqual(response['Location'], self.url)

    def test_a_page_past_the_end_shows_the_last_one(self):
        self.replies(12)
        response = self.client.get(f'{self.url}?page=99')

        self.assertEqual(response.context['comments'].number, 2)
        self.assertContains(response, 'reply 12')
        self.assertNotContains(response, 'No comments yet.')

    def test_a_page_that_is_not_a_number_answers_the_first(self):
        self.replies(12)
        response = self.client.get(f'{self.url}?page=anything')

        self.assertEqual(response.context['comments'].number, 1)
        self.assertContains(response, 'reply 01')

    def test_the_ends_jump_to_the_first_and_the_last_page(self):
        self.replies(25)

        self.assertContains(self.client.get(self.url), '<span class="pager-off" title="first page">')
        self.assertContains(self.client.get(self.url), f'<a href="{self.url}?page=3" title="last page">')
        self.assertContains(
            self.client.get(f'{self.url}?page=2'), f'<a href="{self.url}?page=1" title="first page">'
        )
        self.assertContains(
            self.client.get(f'{self.url}?page=2'), f'<a href="{self.url}?page=3" title="last page">'
        )
        self.assertContains(self.client.get(f'{self.url}?page=3'), '<span class="pager-off" title="last page">')

    def test_the_staff_comment_list_pages_ten_rows_oldest_first(self):
        overseer = User.objects.create_superuser(username='overseer', password='thorn-apples-9')
        self.client.force_login(overseer)
        made = self.replies(11)
        changelist = reverse('admin:board_comment_changelist')

        response = self.client.get(changelist)

        # This list names a reply by its post, its author and its moment, so the rows are read back
        # by primary key: the ten oldest ids, in this order, and the newest one held for page 2.
        self.assertEqual(response.context['cl'].paginator.per_page, 10)
        self.assertEqual([c.pk for c in response.context['cl'].result_list], [c.pk for c in made[:10]])

        second = self.client.get(f'{changelist}?p=2')

        self.assertEqual([c.pk for c in second.context['cl'].result_list], [made[10].pk])


class MemberPageTests(TestCase):
    def setUp(self):
        super().setUp()
        self.writer = User.objects.create_user(username='donne', email='donne@example.com', password='zxc123')
        self.url = reverse('user_detail', args=['donne'])
        self.avatar = f'src="/static/avatars/{self.writer.profile.avatar}"'

    def test_anyone_can_see_the_face_and_the_name(self):
        response = self.client.get(self.url)

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, '<h2>donne</h2>')
        self.assertContains(response, self.avatar)
        self.assertContains(response, 'width="100" height="100"')

    def test_the_address_is_not_for_public_eyes(self):
        self.assertNotContains(self.client.get(self.url), 'donne@example.com')

        self.client.force_login(User.objects.create_user(username='marvell', password='zxc123'))
        self.assertNotContains(self.client.get(self.url), 'donne@example.com')

    def test_staff_sees_the_address_too(self):
        self.client.force_login(User.objects.create_user(username='overseer', password='zxc123', is_staff=True))

        self.assertContains(self.client.get(self.url), 'donne@example.com')

    def test_every_avatar_on_the_board_links_here(self):
        post = self.writer.post_set.create(title='The Canonization', body='For whom have we loved?')
        post.comments.create(author=self.writer, body='Let it be.')
        link = f'href="{self.url}"'

        for url in (reverse('post_list'), reverse('post_detail', args=[post.pk])):
            with self.subTest(url=url):
                self.assertContains(self.client.get(url), link)

    def test_a_name_that_is_not_on_the_board_is_not_found(self):
        self.assertEqual(self.client.get('/user/herbert-never-wrote/').status_code, 404)


class MemberListTests(TestCase):
    def setUp(self):
        self.owner = User.objects.create_user(username='admin', password='zxc123', is_staff=True)
        self.writer = User.objects.create_user(username='donne', password='zxc123')
        self.lurker = User.objects.create_user(username='herbert', password='zxc123')
        self.client.force_login(self.owner)

    def names(self):
        """The rows in the order they came out. Only a name cell opens its link right after the
        <td>, so the avatar cells - which spread over four source lines - stay out of this."""
        source = ' '.join(self.client.get(reverse('member_list')).content.decode().split())

        return re.findall(r'<td><a href="/user/([^/"]+)/">', source)

    def test_every_writer_is_listed_with_a_face_a_name_and_a_type(self):
        response = self.client.get(reverse('member_list'))

        self.assertContains(response, '<th>Avatar</th><th>Name</th><th>Type</th><th>Last action</th><th></th>')
        self.assertContains(response, '<td><a href="/user/donne/">donne</a></td>')
        self.assertContains(response, f'src="{self.writer.profile.avatar_url}" alt="" width="48" height="48"')
        self.assertContains(response, '<td>member</td>')
        self.assertContains(response, '<td>admin</td>')

    def test_the_list_runs_from_the_most_recent_activity(self):
        post = self.writer.post_set.create(title='Holy Sonnets', body='Death, be not proud.')
        post.comments.create(author=self.lurker, body='And yet.')

        # The reply is the newest act on the board, then the post it answered, then the day the
        # admin joined - all they have done here.
        self.assertEqual(self.names(), ['herbert', 'donne', 'admin'])

    def test_a_writer_who_never_wrote_is_placed_by_their_joining(self):
        self.writer.post_set.create(title='Holy Sonnets', body='Death, be not proud.')
        User.objects.filter(pk=self.owner.pk).update(date_joined=timezone.now() + timedelta(days=1))

        self.assertEqual(self.names(), ['admin', 'donne', 'herbert'])

    def test_a_row_prints_the_activity_that_places_it(self):
        post = self.writer.post_set.create(title='Holy Sonnets', body='Death, be not proud.')
        stamp = timezone.localtime(post.created_at).strftime('%Y-%m-%d %H:%M')
        source = ' '.join(self.client.get(reverse('member_list')).content.decode().split())

        # The printed value is the sort key itself, so the column and the order can never disagree:
        # donne is placed by this topic and says so in her own row.
        self.assertIn(f'donne</a></td> <td>member</td> <td>{stamp}</td>', source)

    def test_a_writer_is_refused(self):
        self.client.force_login(self.writer)

        self.assertEqual(self.client.get(reverse('member_list')).status_code, 403)

    def test_a_guest_is_asked_to_log_in(self):
        self.client.logout()

        response = self.client.get(reverse('member_list'))

        self.assertRedirects(response, f'{reverse("login")}?next={reverse("member_list")}')

    def panel(self):
        source = ' '.join(self.client.get(reverse('post_list')).content.decode().split())

        return re.search(r'<p class="stats">(.*?)</p>', source).group(1)

    def test_the_users_figure_links_here_for_staff(self):
        self.assertIn(f'<a href="{reverse("member_list")}">', self.panel())

    def test_the_users_figure_stays_plain_text_for_everyone_else(self):
        self.client.force_login(self.writer)
        self.assertNotIn('<a', self.panel())

        self.client.logout()
        self.assertNotIn('<a', self.panel())


class MemberRoleTests(TestCase):
    """The one write the roll-call offers: a row's type, flipped by a POST from that row.

    Every case here needs two staff accounts, because the acting admin's own row is the row that must
    never offer a button - which is also the shape a real operator has to click through.
    """

    def setUp(self):
        self.owner = User.objects.create_user(username='admin', password='zxc123', is_staff=True)
        self.writer = User.objects.create_user(username='donne', password='zxc123')
        self.other = User.objects.create_user(username='herbert', password='zxc123', is_staff=True)
        self.client.force_login(self.owner)

    def page(self):
        return ' '.join(self.client.get(reverse('member_list')).content.decode().split())

    def test_a_member_is_made_an_admin(self):
        response = self.client.post(reverse('member_role', args=[self.writer.pk]))

        self.assertRedirects(response, reverse('member_list'))
        self.writer.refresh_from_db()
        self.assertTrue(self.writer.is_staff)

    def test_an_admin_is_made_a_member(self):
        self.client.post(reverse('member_role', args=[self.other.pk]))

        self.other.refresh_from_db()
        self.assertFalse(self.other.is_staff)

    def test_the_board_says_which_type_the_person_became(self):
        self.assertContains(self.client.post(reverse('member_role', args=[self.writer.pk]), follow=True),
                            'donne is now an admin.')
        self.assertContains(self.client.post(reverse('member_role', args=[self.other.pk]), follow=True),
                            'herbert is now a member.')

    def test_the_toggle_moves_is_staff_and_nothing_else(self):
        """A board admin is a staff account, never a superuser, and this page cannot make one."""
        overlord = User.objects.create_superuser(username='overseer', email='overseer@example.com',
                                                 password='thorn-apples-9')
        before = (overlord.password, overlord.last_login, overlord.email, overlord.is_superuser)

        self.client.post(reverse('member_role', args=[overlord.pk]))

        overlord.refresh_from_db()
        self.assertFalse(overlord.is_staff)
        self.assertEqual(before, (overlord.password, overlord.last_login, overlord.email, overlord.is_superuser))

    def test_every_other_row_offers_the_button_it_needs(self):
        page = self.page()

        self.assertIn(f'action="{reverse("member_role", args=[self.writer.pk])}"', page)
        self.assertIn('make admin', page)
        self.assertIn(f'action="{reverse("member_role", args=[self.other.pk])}"', page)
        self.assertIn('make member', page)

    def test_the_actors_own_row_offers_no_button(self):
        self.assertNotIn(f'action="{reverse("member_role", args=[self.owner.pk])}"', self.page())

    def test_a_forged_self_change_is_refused(self):
        response = self.client.post(reverse('member_role', args=[self.owner.pk]))

        self.assertEqual(response.status_code, 403)
        self.owner.refresh_from_db()
        self.assertTrue(self.owner.is_staff)

    def test_a_writer_is_refused(self):
        self.client.force_login(self.writer)

        self.assertEqual(self.client.post(reverse('member_role', args=[self.other.pk])).status_code, 403)
        self.other.refresh_from_db()
        self.assertTrue(self.other.is_staff)

    def test_a_guest_is_asked_to_log_in(self):
        self.client.logout()

        response = self.client.post(reverse('member_role', args=[self.writer.pk]))

        self.assertRedirects(response, f'{reverse("login")}?next={reverse("member_role", args=[self.writer.pk])}')
        self.writer.refresh_from_db()
        self.assertFalse(self.writer.is_staff)

    def test_a_get_changes_nothing(self):
        self.assertEqual(self.client.get(reverse('member_role', args=[self.writer.pk])).status_code, 405)
        self.writer.refresh_from_db()
        self.assertFalse(self.writer.is_staff)


class FooterStatsTests(TestCase):
    def panel(self, url='/'):
        """The footer paragraph with its source line breaks flattened: the template spreads the three
        counts over three lines, and only the browser sees them as one."""
        source = ' '.join(self.client.get(url).content.decode().split())
        return re.search(r'<p class="stats">(.*?)</p>', source).group(1).strip()

    def test_an_empty_board_reports_its_emptiness(self):
        self.assertEqual(self.panel(), '0 users &middot; 0 comments &middot; 0 topics')

    def test_one_of_each_takes_the_singular(self):
        writer = User.objects.create_user(username='donne', password='zxc123')
        post = writer.post_set.create(title='Holy Sonnets', body='Death, be not proud.')
        post.comments.create(author=writer, body='And yet.')

        self.assertEqual(self.panel(), '1 user &middot; 1 comment &middot; 1 topic')

    def test_the_three_counts_follow_the_data(self):
        writer = User.objects.create_user(username='donne', password='zxc123')
        herbert = User.objects.create_user(username='herbert', password='zxc123')
        first = writer.post_set.create(title='Holy Sonnets', body='Death, be not proud.')
        writer.post_set.create(title='The Canonization', body='For whom have we loved?')
        first.comments.create(author=writer, body='And yet.')
        first.comments.create(author=herbert, body='Still.')

        self.assertEqual(self.panel(), '2 users &middot; 2 comments &middot; 2 topics')

    def test_a_new_reply_moves_the_number_immediately(self):
        writer = User.objects.create_user(username='donne', password='zxc123')
        post = writer.post_set.create(title='Holy Sonnets', body='Death, be not proud.')

        self.assertEqual(self.panel(), '1 user &middot; 0 comments &middot; 1 topic')
        post.comments.create(author=writer, body='And yet.')
        self.assertEqual(self.panel(), '1 user &middot; 1 comment &middot; 1 topic')

    def test_the_panel_sits_above_the_credit_on_every_page(self):
        writer = User.objects.create_user(username='donne', password='zxc123')
        post = writer.post_set.create(title='Holy Sonnets', body='Death, be not proud.')
        self.client.force_login(writer)

        pages = ['/', reverse('post_detail', args=[post.pk]), reverse('user_detail', args=['donne']),
                 reverse('profile'), reverse('signup'), '/post/9999/']
        for url in pages:
            with self.subTest(url=url):
                source = ' '.join(self.client.get(url).content.decode().split())

                self.assertEqual(self.panel(url), '1 user &middot; 0 comments &middot; 1 topic')
                self.assertLess(source.index('class="stats"'), source.index('Ivan Deus'))


class StorageShapeTests(AvatarTestCase):
    def test_only_an_upload_can_ever_be_addressed_on_disk(self):
        preset = self.root / 'fem-a1.png'
        preset.write_bytes(b'preset')
        outside = self.root.parent / 'victim.png'
        outside.write_bytes(b'keep me')
        self.addCleanup(outside.unlink, True)

        for stored in ('fem-a1.png', '../victim.png', 'uploads/../victim.png', 'uploads/1.gif', ''):
            with self.subTest(stored=stored):
                avatars.forget(stored)

        self.assertTrue(preset.exists())
        self.assertTrue(outside.exists())

    def test_a_stored_value_becomes_one_of_two_url_shapes(self):
        self.assertEqual(avatars.avatar_url('fem-a1.png'), '/static/avatars/fem-a1.png')
        self.assertEqual(avatars.avatar_url('uploads/7.webp'), '/static/avatars/uploads/7.webp')

    def test_only_a_preset_or_an_own_upload_describes_the_row(self):
        user = User.objects.create_user(username='user', password='zxc123')

        user.profile.avatar = 'uploads/1.png'
        self.assertTrue(user.profile.has_uploaded_avatar)
        self.assertEqual(user.profile.picked_preset, '')

        user.profile.avatar = 'male-b1.png'
        self.assertFalse(user.profile.has_uploaded_avatar)
        self.assertEqual(user.profile.picked_preset, 'male-b1.png')


class RenderedAvatarTests(TestCase):
    def test_the_board_renders_an_avatar_next_to_every_author(self):
        user = User.objects.create_user(username='donne', password='zxc123')
        post = user.post_set.create(title='Holy Sonnets', body='Death, be not proud.')
        post.comments.create(author=user, body='And yet.')
        expected = f'src="/static/avatars/{user.profile.avatar}"'

        self.client.force_login(user)
        for url in (reverse('post_list'), reverse('post_detail', args=[post.pk]), reverse('profile')):
            with self.subTest(url=url):
                self.assertContains(self.client.get(url), expected)

    def test_the_signup_page_offers_the_four_presets(self):
        response = self.client.get(reverse('signup'))

        self.assertNotContains(response, 'checked')
        for preset in avatars.AVATAR_PRESETS:
            self.assertContains(response, f'src="/static/avatars/{preset}"')


class ThanksTests(TestCase):
    """Thanking a post: one row per writer and post, toggled from the thread, counted on the
    public member page for everyone."""

    def setUp(self):
        super().setUp()
        self.writer = User.objects.create_user(username='donne', password='zxc123')
        self.reader = User.objects.create_user(username='herbert', password='zxc123')
        self.post = self.writer.post_set.create(title='Holy Sonnets', body='Death, be not proud.')
        self.url = reverse('post_detail', args=[self.post.pk])
        self.thank_url = reverse('post_thank', args=[self.post.pk])
        self.profile_url = reverse('user_detail', args=['donne'])

    def test_a_guest_sees_the_count_but_no_thank_button(self):
        response = self.client.get(self.url)

        self.assertContains(response, '0 thanks')
        self.assertNotContains(response, self.thank_url)
        self.assertContains(self.client.get(self.profile_url), '0 thanks received')

    def test_a_logged_in_writer_can_thank_and_unthank_a_post(self):
        self.client.force_login(self.reader)

        response = self.client.post(self.thank_url)

        self.assertRedirects(response, self.url)
        self.assertTrue(Thank.objects.filter(post=self.post, user=self.reader).exists())
        page = self.client.get(self.url)
        self.assertContains(page, '1 thank')
        self.assertContains(page, f'action="{self.thank_url}"')
        self.assertContains(page, '>unthank</button>')

        response = self.client.post(self.thank_url)

        self.assertRedirects(response, self.url)
        self.assertFalse(Thank.objects.filter(post=self.post, user=self.reader).exists())
        page = self.client.get(self.url)
        self.assertContains(page, '0 thanks')
        self.assertContains(page, '>thank</button>')

    def test_each_writer_can_thank_a_post_only_once(self):
        self.client.force_login(self.reader)
        self.client.post(self.thank_url)
        self.client.post(self.thank_url)
        self.client.post(self.thank_url)

        self.assertEqual(Thank.objects.filter(post=self.post, user=self.reader).count(), 1)

    def test_the_public_profile_shows_total_thanks_received_across_posts(self):
        other = self.writer.post_set.create(title='The Canonization', body='For whom have we loved?')
        third = User.objects.create_user(username='marvell', password='zxc123')
        Thank.objects.create(post=self.post, user=self.reader)
        Thank.objects.create(post=other, user=self.reader)
        Thank.objects.create(post=other, user=third)
        # A thank on someone else's post does not count towards the writer's profile.
        stranger = self.reader.post_set.create(title='To His Coy Mistress', body='Had we but world enough.')
        Thank.objects.create(post=stranger, user=third)

        response = self.client.get(self.profile_url)

        self.assertContains(response, '3 thanks received')
        self.client.force_login(third)
        self.assertContains(self.client.get(self.profile_url), '3 thanks received')
        self.assertContains(self.client.get(reverse('user_detail', args=['herbert'])), '1 thank received')

    def test_a_guest_is_sent_to_login_and_writes_nothing(self):
        response = self.client.post(self.thank_url)

        self.assertRedirects(response, f'{reverse("login")}?next={self.thank_url}')
        self.assertFalse(Thank.objects.exists())

    def test_a_get_is_refused(self):
        self.client.force_login(self.reader)

        self.assertEqual(self.client.get(self.thank_url).status_code, 405)
        self.assertFalse(Thank.objects.exists())

    def test_the_page_number_rides_along_so_the_writer_returns_to_their_page(self):
        self.client.force_login(self.reader)
        for number in range(12):
            self.post.comments.create(author=self.writer, body=f'reply {number:02d}')

        response = self.client.post(self.thank_url, {'page': '2'})

        self.assertEqual(response['Location'], f'{self.url}?page=2')
        self.assertContains(self.client.get(f'{self.url}?page=2'), 'name="page" value="2"')

    def test_deleting_a_post_or_writer_takes_its_thanks_with_it(self):
        self.client.force_login(self.reader)
        self.client.post(self.thank_url)
        self.post.delete()
        self.assertFalse(Thank.objects.exists())

        second = self.reader.post_set.create(title='A Valediction', body='As virtuous men pass mildly away.')
        Thank.objects.create(post=second, user=self.writer)
        self.reader.delete()
        self.assertFalse(Thank.objects.exists())

    def test_the_index_counts_thanks_too(self):
        Thank.objects.create(post=self.post, user=self.reader)

        response = self.client.get(reverse('post_list'))

        self.assertContains(response, '1 thank')
        self.assertContains(response, 'Holy Sonnets')


class SectionTests(TestCase):
    """Collapsible post sections: staff create and order them, a post picks one, and the public
    index prints every section in position order inside a native <details>."""

    def setUp(self):
        super().setUp()
        self.admin = User.objects.create_user(username='admin', password='zxc123', is_staff=True)
        self.writer = User.objects.create_user(username='donne', password='zxc123')
        self.client.force_login(self.admin)

    def make_section(self, name, position=None):
        if position is None:
            position = (Section.objects.order_by('-position').values_list('position', flat=True).first() or 0) + 1
        return Section.objects.create(name=name, position=position)

    def test_a_guest_is_sent_to_login_and_a_writer_is_refused(self):
        section = self.make_section('Guarded')

        self.client.logout()
        self.assertRedirects(
            self.client.get(reverse('section_list')),
            f'{reverse("login")}?next={reverse("section_list")}',
        )
        self.assertRedirects(
            self.client.post(reverse('section_create'), {'name': 'Nope'}),
            f'{reverse("login")}?next={reverse("section_create")}',
        )

        self.client.force_login(self.writer)
        self.assertEqual(self.client.get(reverse('section_list')).status_code, 403)
        self.assertEqual(self.client.post(reverse('section_create'), {'name': 'Nope'}).status_code, 403)
        self.assertEqual(
            self.client.post(reverse('section_update', args=[section.pk]), {'name': 'Hijacked'}).status_code,
            403,
        )
        self.assertEqual(
            self.client.post(reverse('section_move', args=[section.pk]), {'direction': 'down'}).status_code,
            403,
        )
        self.assertEqual(self.client.post(reverse('section_delete', args=[section.pk])).status_code, 403)
        self.assertEqual(Section.objects.count(), 1)
        self.assertEqual(Section.objects.get(pk=section.pk).name, 'Guarded')

    def test_an_admin_can_create_a_section_and_the_name_is_capped_at_150_characters(self):
        self.assertContains(self.client.get(reverse('section_list')), 'No sections yet.')

        response = self.client.post(reverse('section_create'), {'name': 'Creative writing'})

        self.assertRedirects(response, reverse('section_list'))
        created = Section.objects.get(name='Creative writing')
        self.assertEqual(created.position, 1)
        self.assertContains(self.client.get(reverse('section_list')), 'Creative writing')

        too_long = 'x' * 151
        response = self.client.post(reverse('section_create'), {'name': too_long})
        self.assertEqual(response.status_code, 200)
        self.assertFormError(
            response.context['form'], 'name', 'Ensure this value has at most 150 characters (it has 151).'
        )
        self.assertFalse(Section.objects.filter(name=too_long).exists())

        longest = 'y' * 150
        self.assertRedirects(self.client.post(reverse('section_create'), {'name': longest}), reverse('section_list'))
        self.assertEqual(Section.objects.get(name=longest).position, 2)

    def test_an_admin_can_rename_a_section_and_the_same_limit_applies(self):
        section = self.make_section('Old name')

        response = self.client.post(reverse('section_update', args=[section.pk]), {'name': 'New name'})

        self.assertRedirects(response, reverse('section_list'))
        section.refresh_from_db()
        self.assertEqual(section.name, 'New name')

        too_long = 'z' * 151
        response = self.client.post(reverse('section_update', args=[section.pk]), {'name': too_long})
        self.assertEqual(response.status_code, 200)
        self.assertFormError(
            response.context['form'], 'name', 'Ensure this value has at most 150 characters (it has 151).'
        )
        section.refresh_from_db()
        self.assertEqual(section.name, 'New name')

    def test_an_admin_can_sort_sections_up_and_down(self):
        first = self.make_section('First')
        second = self.make_section('Second')
        third = self.make_section('Third')

        def names():
            return list(Section.objects.order_by('position', 'id').values_list('name', flat=True))

        response = self.client.post(reverse('section_move', args=[third.pk]), {'direction': 'up'})
        self.assertRedirects(response, reverse('section_list'))
        self.assertEqual(names(), ['First', 'Third', 'Second'])
        self.assertEqual(
            list(Section.objects.order_by('position', 'id').values_list('position', flat=True)),
            [1, 2, 3],
        )

        self.client.post(reverse('section_move', args=[first.pk]), {'direction': 'up'})
        self.assertEqual(names(), ['First', 'Third', 'Second'])

        self.client.post(reverse('section_move', args=[third.pk]), {'direction': 'down'})
        self.assertEqual(names(), ['First', 'Second', 'Third'])

        self.client.post(reverse('section_move', args=[third.pk]), {'direction': 'down'})
        self.assertEqual(names(), ['First', 'Second', 'Third'])

        self.assertEqual(self.client.get(reverse('section_move', args=[second.pk])).status_code, 405)

    def test_deleting_a_section_keeps_its_posts_uncategorized(self):
        section = self.make_section('Temporary')
        post = self.writer.post_set.create(title='Survivor', body='Still here.', section=section)

        response = self.client.post(reverse('section_delete', args=[section.pk]))

        self.assertRedirects(response, reverse('section_list'))
        self.assertFalse(Section.objects.filter(pk=section.pk).exists())
        post.refresh_from_db()
        self.assertIsNone(post.section_id)
        self.assertContains(self.client.get(reverse('post_list')), 'Survivor')

    def test_the_index_renders_posts_in_collapsible_sections_in_order(self):
        literature = self.make_section('Literature reviews')
        other = self.make_section('Other stuff')
        self.writer.post_set.create(title='Review of Donne', body='A close reading.', section=literature)
        self.writer.post_set.create(title='Loose note', body='No section.')

        response = self.client.get(reverse('post_list'))
        html = response.content.decode()

        self.assertContains(response, f'<details class="post-section" data-section-id="{literature.pk}" open>')
        self.assertContains(response, '<summary>')
        self.assertContains(response, 'Literature reviews')
        self.assertContains(response, 'Other stuff')
        self.assertContains(response, '1 post')
        self.assertContains(response, 'No posts in this section yet.')
        self.assertContains(response, 'Uncategorized')
        self.assertContains(response, 'data-section-toggle="close"')
        self.assertContains(response, 'localStorage')
        self.assertLess(html.index('Review of Donne'), html.index(f'data-section-id="{other.pk}"'))
        self.assertLess(html.index(f'data-section-id="{other.pk}"'), html.index('Uncategorized'))
        self.assertLess(html.index('Uncategorized'), html.index('Loose note'))

    def test_a_post_can_be_created_in_a_section_and_edited_out_of_it(self):
        section = self.make_section('Creative writing')
        self.client.force_login(self.writer)

        response = self.client.get(reverse('post_create'))
        self.assertContains(response, 'name="section"')
        self.assertContains(response, f'<option value="{section.pk}">{section.name}</option>')

        response = self.client.post(
            reverse('post_create'),
            {'title': 'Filed under craft', 'body': 'A body.', 'section': section.pk},
        )
        post = Post.objects.get(title='Filed under craft')
        self.assertRedirects(response, reverse('post_detail', args=[post.pk]))
        self.assertEqual(post.section_id, section.pk)

        response = self.client.get(reverse('post_update', args=[post.pk]))
        self.assertContains(response, f'<option value="{section.pk}" selected>{section.name}</option>')

        response = self.client.post(
            reverse('post_update', args=[post.pk]),
            {'title': 'Filed under craft', 'body': 'A body.', 'section': ''},
        )
        self.assertRedirects(response, reverse('post_detail', args=[post.pk]))
        post.refresh_from_db()
        self.assertIsNone(post.section_id)

    def test_seed_board_creates_the_two_example_sections_in_order_and_files_the_posts(self):
        call_command('seed_board', verbosity=0, stdout=io.StringIO())

        sections = list(Section.objects.order_by('position', 'id'))
        self.assertEqual([section.name for section in sections], ['Literature reviews', 'Other stuff'])
        self.assertEqual([section.position for section in sections], [1, 2])
        self.assertEqual(Post.objects.filter(section=sections[0]).count(), 10)
        self.assertEqual(Post.objects.filter(section=sections[1]).count(), 10)
        self.assertFalse(Post.objects.filter(section__isnull=True).exists())
