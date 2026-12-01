"""Admin-only user management (decision D6.3).

Since self-registration was removed, local accounts are created here
by administrators; the page generates a one-time password to hand to
the new user. GitHub users do not appear here — they sign in via
OAuth and get an account on first login.
"""
from passlib.hash import argon2
from nicegui import ui, app
import secrets

from timelink.web.pages import navbar
from timelink.web.models.user import User


class AdminUsersPage:

    def __init__(self, timelink_app) -> None:
        self.users_db = timelink_app.users_db

        @ui.page('/admin/users')
        async def admin_users():
            if not app.storage.user.get('is_admin', False):
                ui.label('Administrators only.').classes(
                    'text-red-500 font-semibold text-lg')
                return
            with navbar.header():
                ui.page_title("Create User")
                ui.markdown('#### **Create a local user account**').classes(
                    'ml-2 mb-4 text-orange-500')

                name = ui.input('Full name').classes('w-72')
                nickname = ui.input('Username (nickname, unique)').classes('w-72')
                email = ui.input('Email').classes('w-72')

                generated = {}

                with ui.row().classes('items-center gap-2 mt-2'):
                    def generate_password():
                        generated['value'] = secrets.token_urlsafe(12)
                        password_display.set_text(generated['value'])

                    ui.button('Generate one-time password',
                              on_click=generate_password).props('dense unelevated')
                    password_display = ui.label('').classes(
                        'font-mono font-bold text-blue-700')

                def create_user():
                    if not all([name.value, nickname.value, email.value,
                                generated.get('value')]):
                        ui.notify('Fill all fields and generate a password.',
                                  type='warning')
                        return
                    try:
                        with self.users_db.session() as session:
                            if (session.query(User)
                                       .filter(User.nickname == nickname.value)
                                       .first() is not None):
                                ui.notify('This username is already taken.',
                                          type='negative')
                                return
                            self.users_db.add_user(
                                User(
                                    name=name.value,
                                    nickname=nickname.value,
                                    email=email.value,
                                    hashed_password=argon2.hash(generated['value']),
                                    is_admin=False,
                                ),
                                session=session)
                            session.commit()
                        ui.notify(
                            f'User {nickname.value} created. '
                            'Hand over the one-time password securely; '
                            'the user should change it after first login.',
                            type='positive', close_button='OK', multi_line=True)
                        name.set_value(None)
                        nickname.set_value(None)
                        email.set_value(None)
                        password_display.set_text('')
                        generated.clear()
                    except Exception as e:
                        ui.notify(f'Could not create user: {e}',
                                  type='negative', close_button='OK')

                ui.button('Create user', on_click=create_user).classes(
                    'mt-2 bg-orange-500 text-white')
