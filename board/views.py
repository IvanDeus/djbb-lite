from django.contrib.auth.decorators import login_required
from django.contrib.auth import authenticate, login, update_session_auth_hash
from django.contrib.auth.models import User
from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import Count, DateTimeField, F, Max
from django.db.models.functions import Coalesce, Greatest
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_POST

from . import avatars
from .forms import CommentForm, PasswordChangeForm, PostForm, ProfileForm, RegistrationForm, SectionForm
from .models import Comment, Post, Section, Thank


def _can_manage(user, post):
    return user.is_staff or post.author_id == user.pk


def _require_staff(user):
    if not user.is_staff:
        raise PermissionDenied


def post_list(request):
    posts = list(
        Post.objects.select_related('author__profile')
        .annotate(thanks_count=Count('thanks'))
        .order_by('-created_at')
    )
    sections = list(Section.objects.order_by('position', 'id'))
    section_groups = [
        {
            'section': section,
            'posts': [post for post in posts if post.section_id == section.pk],
        }
        for section in sections
    ]
    unsectioned = [post for post in posts if post.section_id is None]
    return render(
        request,
        'board/post_list.html',
        {
            'posts': posts,
            'section_groups': section_groups,
            'unsectioned': unsectioned,
        },
    )


def post_detail(request, pk):
    post = (
        Post.objects.select_related('author__profile')
        .annotate(thanks_count=Count('thanks'))
        .filter(pk=pk)
        .first()
    )
    if post is None:
        # Answering it here rather than raising: with DEBUG on, Django replaces any handler404 with
        # its own technical page, so a raised 404 would show a stack trace instead of this.
        return render(request, 'board/post_missing.html', status=404)
    if request.method == 'POST':
        form = CommentForm(request.POST)
        if form.is_valid():
            comment = form.save(commit=False)
            comment.post = post
            comment.author = request.user
            comment.save()
            # Land on the page that holds the reply just written, so the writer is not sent back to
            # what they had already read. `page` stays out of the address while one page is all there
            # is - a first reply belongs at the plain thread URL.
            last_page = Paginator(post.comments.all(), Comment.PER_PAGE).num_pages
            thread = reverse('post_detail', args=[post.pk])
            return redirect(f'{thread}?page={last_page}' if last_page > 1 else thread)
    else:
        form = CommentForm()
    # get_page() answers a page that does not exist with the last page that does, so a hand-typed
    # ?page=99 on a three-reply thread shows those three replies rather than an empty list under the
    # words "No comments yet."
    comments = Paginator(post.comments.select_related('author__profile'), Comment.PER_PAGE).get_page(
        request.GET.get('page')
    )
    thanked = (
        request.user.is_authenticated
        and Thank.objects.filter(post=post, user=request.user).exists()
    )
    return render(
        request,
        'board/post_detail.html',
        {
            'post': post,
            'comments': comments,
            'comment_form': form,
            'can_manage': _can_manage(request.user, post),
            'thanked': thanked,
        },
    )


@login_required
@require_POST
def post_thank(request, pk):
    """Toggle the signed-in writer's thank on a post.

    The POST twin of the button on the thread: a guest is sent to login by the decorator above,
    and a logged-in GET is a 405 rather than a second way to write. `page` rides along in a hidden
    field so the writer returns to the page of replies they were reading.
    """
    post = get_object_or_404(Post, pk=pk)
    thank, created = Thank.objects.get_or_create(post=post, user=request.user)
    if not created:
        thank.delete()

    thread = reverse('post_detail', args=[post.pk])
    page = request.POST.get('page', '')
    return redirect(f'{thread}?page={page}' if page.isdigit() and int(page) > 1 else thread)


def user_detail(request, username):
    """One board member, at the size their picture was made for. Public, because the board shows
    these faces everywhere; the e-mail address is the one thing held back for staff."""
    person = get_object_or_404(User.objects.select_related('profile'), username=username)
    thanks_count = Thank.objects.filter(post__author=person).count()
    return render(
        request,
        'board/user_detail.html',
        {'person': person, 'show_email': request.user.is_staff, 'thanks_count': thanks_count},
    )


@login_required
def member_list(request):
    """The board's people, the one who wrote most recently first.

    Staff only, and the refusal is split the way the board's admin splits it: `login_required`
    sends a guest to the login page, and a writer who is not staff gets a 403 for having already
    logged in. Someone who never wrote is placed by the day they joined, so the ordering has no
    hole in it.
    """
    _require_staff(request.user)

    people = (
        User.objects.select_related('profile')
        .annotate(
            last_activity=Coalesce(
                Greatest(Max('post__created_at'), Max('comment__created_at')),
                F('date_joined'),
                output_field=DateTimeField(),
            )
        )
        .order_by('-last_activity')
    )

    return render(request, 'board/member_list.html', {'people': people})


@login_required
@require_POST
def member_role(request, pk):
    """Switch one member between `member` and `admin` — the type the roll-call prints.

    `is_staff` is the only thing moved and the only thing written back: a superuser is not a rank the
    board hands out, and `/admin/auth/user/` stays the place where one is. The refusals are
    `member_list`'s own split rather than `post_update`'s redirect — that redirect exists to hide
    which post ids exist, and nothing is hidden on a page that already lists every account, where a
    quiet bounce back would read as success to a forged request.

    `login_required` sits outermost so a guest is asked to log in whichever verb they used;
    `require_POST` beneath it makes a logged-in GET a 405 rather than a second way to write.
    """
    _require_staff(request.user)

    person = get_object_or_404(User, pk=pk)

    # The page never puts a button on the acting admin's own row, so a POST naming that row did not
    # come from the form. Locking everyone out of /members/ is the failure to design out.
    if person.pk == request.user.pk:
        raise PermissionDenied

    person.is_staff = not person.is_staff
    # Narrowed on purpose: neither password nor date_joined nor is_superuser rides along.
    person.save(update_fields=['is_staff'])

    role = 'an admin' if person.is_staff else 'a member'
    messages.success(request, f'{person.username} is now {role}.')

    return redirect('member_list')


@login_required
def section_list(request):
    """The staff manager for the collapsible sections on the public index.

    A guest is sent to login by `login_required`; a signed-in writer who is not staff gets a 403,
    the same split `/members/` makes.
    """
    _require_staff(request.user)
    sections = list(
        Section.objects.annotate(post_count=Count('posts')).order_by('position', 'id')
    )
    return render(request, 'board/section_list.html', {'sections': sections})


@login_required
def section_create(request):
    _require_staff(request.user)
    form = SectionForm(request.POST or None)
    if request.method == 'POST' and form.is_valid():
        section = form.save(commit=False)
        current_max = Section.objects.aggregate(max_position=Max('position'))['max_position'] or 0
        section.position = current_max + 1
        section.save()
        messages.success(request, f'Section "{section.name}" created.')
        return redirect('section_list')
    return render(request, 'board/section_form.html', {'form': form, 'editing': False})


@login_required
def section_update(request, pk):
    _require_staff(request.user)
    section = get_object_or_404(Section, pk=pk)
    form = SectionForm(request.POST or None, instance=section)
    if request.method == 'POST' and form.is_valid():
        form.save()
        messages.success(request, f'Section "{section.name}" renamed.')
        return redirect('section_list')
    return render(request, 'board/section_form.html', {'form': form, 'editing': True})


@login_required
@require_POST
def section_move(request, pk):
    """Move one section one step up or down, rewriting the packed positions afterwards.

    Swapping whole rows instead of editing `position` directly keeps the order stable even when an
    older row arrived with duplicate positions: every move first reads the deterministic order and
    then numbers it 1..n.
    """
    _require_staff(request.user)
    section = get_object_or_404(Section, pk=pk)
    direction = request.POST.get('direction')

    if direction in ('up', 'down'):
        with transaction.atomic():
            sections = list(Section.objects.select_for_update().order_by('position', 'id'))
            current = next(index for index, item in enumerate(sections) if item.pk == section.pk)
            target = current - 1 if direction == 'up' else current + 1
            if 0 <= target < len(sections):
                sections[current], sections[target] = sections[target], sections[current]
                for position, item in enumerate(sections, start=1):
                    Section.objects.filter(pk=item.pk).update(position=position)

    return redirect('section_list')


@login_required
@require_POST
def section_delete(request, pk):
    _require_staff(request.user)
    section = get_object_or_404(Section, pk=pk)
    name = section.name
    section.delete()
    messages.success(request, f'Section "{name}" deleted; its posts are now uncategorized.')
    return redirect('section_list')


@login_required
def post_create(request):
    form = PostForm(request.POST or None)
    if request.method == 'POST' and form.is_valid():
        post = form.save(commit=False)
        post.author = request.user
        post.save()
        return redirect('post_detail', pk=post.pk)
    return render(request, 'board/post_form.html', {'form': form, 'editing': False})


@login_required
def post_update(request, pk):
    post = get_object_or_404(Post, pk=pk)
    if not _can_manage(request.user, post):
        return redirect('post_detail', pk=pk)
    form = PostForm(request.POST or None, instance=post)
    if request.method == 'POST' and form.is_valid():
        form.save()
        return redirect('post_detail', pk=pk)
    return render(request, 'board/post_form.html', {'form': form, 'editing': True})


@login_required
def post_delete(request, pk):
    post = get_object_or_404(Post, pk=pk)
    if not _can_manage(request.user, post):
        return redirect('post_detail', pk=pk)
    if request.method == 'POST':
        post.delete()
        return redirect(reverse('post_list'))
    return render(request, 'board/post_confirm_delete.html', {'post': post})


def signup(request):
    form = RegistrationForm(request.POST or None, request.FILES or None)
    if request.method == 'POST' and form.is_valid():
        username = form.cleaned_data['username']
        password = form.cleaned_data['password']

        # The receiver in signals.py gives the new row the id % 4 preset, which the picked one
        # replaces here - so the NOT NULL column is never left waiting on an upload.
        user = User.objects.create_user(username=username, email=form.cleaned_data['email'], password=password)
        user.profile.set_avatar(form.cleaned_data['avatar'], form.cleaned_data['avatar_file'])

        login(request, authenticate(username=username, password=password))
        return redirect('post_list')
    return render(request, 'registration/signup.html', {'form': form, 'presets': avatars.AVATAR_PRESETS})


@login_required
def profile(request):
    user_profile = request.user.profile
    posting = request.method == 'POST'
    # One page, two forms: the button that came back decides which one is bound, so a rejected
    # password never paints errors over the avatar picker beside it.
    changing_password = posting and 'change_password' in request.POST
    saving_avatar = posting and not changing_password

    avatar_form = ProfileForm(
        request.POST if saving_avatar else None,
        request.FILES if saving_avatar else None,
        initial={'avatar': user_profile.picked_preset},
    )
    password_form = PasswordChangeForm(request.user, request.POST if changing_password else None)

    if changing_password and password_form.is_valid():
        password_form.save()
        # The session is keyed to the password hash, so without this the visitor is logged out by
        # their own successful change.
        update_session_auth_hash(request, password_form.user)
        messages.success(request, 'Password changed.')
        return redirect('profile')

    if saving_avatar and avatar_form.is_valid():
        user_profile.set_avatar(avatar_form.cleaned_data['avatar'] or user_profile.avatar, avatar_form.cleaned_data['avatar_file'])
        return redirect('profile')

    return render(
        request,
        'board/profile.html',
        {
            'profile': user_profile,
            'form': avatar_form,
            'password_form': password_form,
            'presets': avatars.AVATAR_PRESETS,
        },
    )
