from pipelette.limits import RateLimiter


class Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


def test_actions_under_the_limit_are_allowed():
    limiter = RateLimiter(Clock())

    assert [limiter.take("nas", "sms", 3) for _ in range(3)] == [None, None, None]


def test_action_over_the_limit_is_refused_with_the_wait():
    clock = Clock()
    limiter = RateLimiter(clock)
    limiter.take("nas", "sms", 2)
    clock.now += 600
    limiter.take("nas", "sms", 2)
    clock.now += 60

    # The oldest action leaves the window 3600 s after it happened.
    assert limiter.take("nas", "sms", 2) == 3600 - 660


def test_refused_actions_are_not_counted():
    clock = Clock()
    limiter = RateLimiter(clock)
    limiter.take("nas", "sms", 1)
    for _ in range(50):
        assert limiter.take("nas", "sms", 1) is not None

    clock.now += 3600

    assert limiter.take("nas", "sms", 1) is None


def test_room_comes_back_as_time_passes():
    clock = Clock()
    limiter = RateLimiter(clock)
    limiter.take("nas", "sms", 2)
    clock.now += 1800
    limiter.take("nas", "sms", 2)
    assert limiter.take("nas", "sms", 2) is not None

    clock.now += 1800

    assert limiter.take("nas", "sms", 2) is None
    assert limiter.take("nas", "sms", 2) is not None


def test_clients_and_kinds_are_counted_apart():
    limiter = RateLimiter(Clock())
    assert limiter.take("nas", "sms", 1) is None

    assert limiter.take("ad-server", "sms", 1) is None
    assert limiter.take("nas", "calls", 1) is None
    assert limiter.take("nas", "sms", 1) is not None


def test_a_limit_of_zero_refuses_everything():
    limiter = RateLimiter(Clock())

    assert limiter.take("nas", "sms", 0) == 3600


def test_wait_is_at_least_one_second():
    clock = Clock()
    limiter = RateLimiter(clock)
    limiter.take("nas", "sms", 1)
    clock.now += 3599.9

    assert limiter.take("nas", "sms", 1) == 1
