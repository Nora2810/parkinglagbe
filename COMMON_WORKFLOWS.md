# Driver account workflow

The app now supports driver registration, sign-in, sign-out, and a signed-in driver dashboard. The login session uses a random server-side token in an HTTP-only cookie and expires after 12 hours.

Bookings created while signed in are linked to that driver in `booking_owners`. Drivers can see their own bookings in the availability page, and booking time changes are limited to the owner. Existing bookings cannot be assigned automatically because the old schema does not identify their owners.

New account and session tables are created by `init_db()`; no existing tables are altered. Payment, host administration, and attendant accounts are outside this change.

## Local setup

Copy `backend/.env.example` to `backend/.env` and fill in the local MySQL settings. Keep `.env` out of Git. Start the app using the project run instructions, then register a driver from the home page or sign in with an existing account.
