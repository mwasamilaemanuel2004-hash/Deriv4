"""Stochastic processes and derivative pricing.

The pricing functions are checked against each other: the binomial tree and the
finite-difference solver must converge to the closed-form Black-Scholes value as
their grids refine, and Monte Carlo must agree within its own standard error.
That cross-check is the only reason to trust any of them.

Conventions: ``maturity`` is in years, ``rate`` and ``sigma`` are annualised,
``spot`` and ``strike`` are in price units. Greeks are per unit of the
underlying, per unit of volatility and per year, not scaled per 1%.
"""

from dataclasses import dataclass

import numpy as np
from numpy.typing import ArrayLike, NDArray

SQRT_TWO_PI = np.sqrt(2.0 * np.pi)


class PricingError(ValueError):
    """The pricing problem is not well defined."""


def _validate(spot: float, strike: float, rate: float, sigma: float, maturity: float) -> None:
    if spot <= 0 or strike <= 0:
        raise PricingError("spot and strike must be positive")
    if maturity <= 0:
        raise PricingError("maturity must be positive")
    if sigma <= 0:
        raise PricingError("sigma must be positive")


def _kind(kind: str) -> str:
    lowered = kind.lower()
    if lowered not in {"call", "put"}:
        raise PricingError("kind must be 'call' or 'put'")
    return lowered


def normal_cdf(value: float) -> float:
    return float(0.5 * (1.0 + _erf(value / np.sqrt(2.0))))


def normal_pdf(value: float) -> float:
    return float(np.exp(-0.5 * value * value) / SQRT_TWO_PI)


def _erf(value: float) -> float:
    # Abramowitz & Stegun 7.1.26, |error| < 1.5e-7.
    sign = -1.0 if value < 0 else 1.0
    x = abs(value)
    t = 1.0 / (1.0 + 0.3275911 * x)
    y = 1.0 - (
        ((((1.061405429 * t - 1.453152027) * t + 1.421413741) * t - 0.284496736) * t + 0.254829592)
        * t
        * np.exp(-x * x)
    )
    return sign * y


@dataclass(frozen=True)
class Greeks:
    price: float
    delta: float
    gamma: float
    vega: float
    theta: float
    rho: float
    vanna: float
    volga: float
    charm: float

    def as_dict(self) -> dict[str, float]:
        return {
            "price": self.price,
            "delta": self.delta,
            "gamma": self.gamma,
            "vega": self.vega,
            "theta": self.theta,
            "rho": self.rho,
            "vanna": self.vanna,
            "volga": self.volga,
            "charm": self.charm,
        }


def black_scholes(
    spot: float, strike: float, rate: float, sigma: float, maturity: float, kind: str = "call"
) -> Greeks:
    """Black-Scholes-Merton price and Greeks for a European option."""

    _validate(spot, strike, rate, sigma, maturity)
    option = _kind(kind)
    root = sigma * np.sqrt(maturity)
    d1 = (np.log(spot / strike) + (rate + 0.5 * sigma**2) * maturity) / root
    d2 = d1 - root
    discount = np.exp(-rate * maturity)
    density = normal_pdf(d1)
    vega = spot * density * np.sqrt(maturity)
    vanna = -density * d2 / sigma
    volga = vega * d1 * d2 / sigma
    charm = -density * (2.0 * rate * maturity - d2 * root) / (2.0 * maturity * root)
    if option == "call":
        price = spot * normal_cdf(d1) - strike * discount * normal_cdf(d2)
        delta = normal_cdf(d1)
        theta = -spot * density * sigma / (2.0 * np.sqrt(maturity)) - rate * strike * discount * normal_cdf(
            d2
        )
        rho = strike * maturity * discount * normal_cdf(d2)
    else:
        price = strike * discount * normal_cdf(-d2) - spot * normal_cdf(-d1)
        delta = normal_cdf(d1) - 1.0
        theta = -spot * density * sigma / (2.0 * np.sqrt(maturity)) + rate * strike * discount * normal_cdf(
            -d2
        )
        rho = -strike * maturity * discount * normal_cdf(-d2)
    return Greeks(
        price=float(price),
        delta=float(delta),
        gamma=float(density / (spot * root)),
        vega=float(vega),
        theta=float(theta),
        rho=float(rho),
        vanna=float(vanna),
        volga=float(volga),
        charm=float(charm),
    )


def binomial_price(
    spot: float,
    strike: float,
    rate: float,
    sigma: float,
    maturity: float,
    kind: str = "call",
    steps: int = 500,
) -> float:
    """Cox-Ross-Rubinstein binomial price for a European option."""

    _validate(spot, strike, rate, sigma, maturity)
    option = _kind(kind)
    if steps < 1:
        raise PricingError("steps must be at least 1")
    dt = maturity / steps
    up = float(np.exp(sigma * np.sqrt(dt)))
    down = 1.0 / up
    probability = (np.exp(rate * dt) - down) / (up - down)
    if not 0.0 <= probability <= 1.0:
        raise PricingError("risk-neutral probability outside [0, 1]; reduce the time step")
    discount = np.exp(-rate * dt)
    nodes = np.arange(steps + 1)
    terminal = spot * up ** (steps - nodes) * down**nodes
    values = np.maximum(terminal - strike, 0.0) if option == "call" else np.maximum(strike - terminal, 0.0)
    for _ in range(steps - 1, -1, -1):
        values = discount * (probability * values[:-1] + (1.0 - probability) * values[1:])
    return float(values[0])


def _solve_tridiagonal(lower: NDArray, diag: NDArray, upper: NDArray, rhs: NDArray) -> NDArray:
    size = diag.size
    c = upper.copy()
    d = rhs.copy()
    b = diag.copy()
    for index in range(1, size):
        factor = lower[index - 1] / b[index - 1]
        b[index] -= factor * c[index - 1]
        d[index] -= factor * d[index - 1]
    solution = np.empty(size)
    solution[-1] = d[-1] / b[-1]
    for index in range(size - 2, -1, -1):
        solution[index] = (d[index] - c[index] * solution[index + 1]) / b[index]
    return solution


def pde_price(
    spot: float,
    strike: float,
    rate: float,
    sigma: float,
    maturity: float,
    kind: str = "call",
    *,
    space_steps: int = 200,
    time_steps: int = 200,
) -> float:
    """Black-Scholes PDE solved by Crank-Nicolson on a uniform price grid."""

    _validate(spot, strike, rate, sigma, maturity)
    option = _kind(kind)
    if space_steps < 10 or time_steps < 1:
        raise PricingError("space_steps must be at least 10 and time_steps at least 1")
    top = max(4.0 * strike, 2.0 * spot)
    grid = np.linspace(0.0, top, space_steps + 1)
    dt = maturity / time_steps
    values = np.maximum(grid - strike, 0.0) if option == "call" else np.maximum(strike - grid, 0.0)

    index = np.arange(1, space_steps)
    a = 0.25 * dt * (sigma**2 * index**2 - rate * index)
    b = -0.5 * dt * (sigma**2 * index**2 + rate)
    c = 0.25 * dt * (sigma**2 * index**2 + rate * index)

    lower = -a[1:]
    upper = -c[:-1]
    diagonal = 1.0 - b

    for step in range(time_steps):
        remaining = maturity - step * dt
        interior = values[1:-1]
        rhs = a * values[:-2] + (1.0 + b) * interior + c * values[2:]
        if option == "call":
            left = 0.0
            right = float(top - strike * np.exp(-rate * remaining))
        else:
            left = float(strike * np.exp(-rate * remaining))
            right = 0.0
        rhs[0] += a[0] * left
        rhs[-1] += c[-1] * right
        values[1:-1] = _solve_tridiagonal(lower, diagonal, upper, rhs)
        values[0] = left
        values[-1] = right

    return float(np.interp(spot, grid, values))


def implied_volatility(
    price: float,
    spot: float,
    strike: float,
    rate: float,
    maturity: float,
    kind: str = "call",
    *,
    tolerance: float = 1e-8,
    max_iterations: int = 200,
) -> float:
    """Invert Black-Scholes by bisection. Raises when the price is not attainable."""

    if price <= 0:
        raise PricingError("price must be positive")
    low, high = 1e-6, 5.0
    lower_bound = black_scholes(spot, strike, rate, low, maturity, kind).price
    upper_bound = black_scholes(spot, strike, rate, high, maturity, kind).price
    if not lower_bound <= price <= upper_bound:
        raise PricingError(
            f"price {price} is outside the attainable range [{lower_bound:.6f}, {upper_bound:.6f}]"
        )
    for _ in range(max_iterations):
        middle = 0.5 * (low + high)
        value = black_scholes(spot, strike, rate, middle, maturity, kind).price
        if abs(value - price) < tolerance:
            return middle
        if value < price:
            low = middle
        else:
            high = middle
    return 0.5 * (low + high)


@dataclass(frozen=True)
class MonteCarloResult:
    price: float
    standard_error: float
    paths: int
    steps: int

    @property
    def confidence_interval(self) -> tuple[float, float]:
        return (
            self.price - 1.96 * self.standard_error,
            self.price + 1.96 * self.standard_error,
        )


def gbm_paths(
    spot: float,
    mu: float,
    sigma: float,
    maturity: float,
    *,
    steps: int = 252,
    paths: int = 1000,
    seed: int = 0,
) -> NDArray[np.float64]:
    """Geometric Brownian motion paths, shape ``(paths, steps + 1)``."""

    if spot <= 0 or sigma < 0 or maturity <= 0:
        raise PricingError("spot and maturity must be positive and sigma non-negative")
    if steps < 1 or paths < 1:
        raise PricingError("steps and paths must be at least 1")
    generator = np.random.default_rng(seed)
    dt = maturity / steps
    shocks = generator.standard_normal((paths, steps))
    increments = (mu - 0.5 * sigma**2) * dt + sigma * np.sqrt(dt) * shocks
    cumulative = np.cumsum(increments, axis=1)
    out = np.empty((paths, steps + 1))
    out[:, 0] = spot
    out[:, 1:] = spot * np.exp(cumulative)
    return out


def ou_paths(
    mean: float,
    speed: float,
    sigma: float,
    start: float,
    maturity: float,
    *,
    steps: int = 252,
    paths: int = 1000,
    seed: int = 0,
) -> NDArray[np.float64]:
    """Ornstein-Uhlenbeck paths with the exact transition law."""

    if speed <= 0 or sigma < 0 or maturity <= 0:
        raise PricingError("speed and maturity must be positive")
    generator = np.random.default_rng(seed)
    dt = maturity / steps
    decay = np.exp(-speed * dt)
    scale = sigma * np.sqrt((1.0 - np.exp(-2.0 * speed * dt)) / (2.0 * speed))
    out = np.empty((paths, steps + 1))
    out[:, 0] = start
    shocks = generator.standard_normal((paths, steps))
    for step in range(1, steps + 1):
        out[:, step] = mean + (out[:, step - 1] - mean) * decay + scale * shocks[:, step - 1]
    return out


def jump_diffusion_paths(
    spot: float,
    mu: float,
    sigma: float,
    maturity: float,
    *,
    intensity: float,
    jump_mean: float,
    jump_std: float,
    steps: int = 252,
    paths: int = 1000,
    seed: int = 0,
) -> NDArray[np.float64]:
    """Merton jump diffusion: GBM plus compound Poisson log jumps."""

    if intensity < 0 or jump_std < 0:
        raise PricingError("intensity and jump_std must be non-negative")
    generator = np.random.default_rng(seed)
    dt = maturity / steps
    drift = (mu - 0.5 * sigma**2 - intensity * (np.exp(jump_mean + 0.5 * jump_std**2) - 1.0)) * dt
    diffusion = sigma * np.sqrt(dt) * generator.standard_normal((paths, steps))
    counts = generator.poisson(intensity * dt, size=(paths, steps))
    sizes = jump_mean + jump_std * generator.standard_normal((paths, steps))
    jumps = np.where(counts > 0, counts * sizes, 0.0)
    cumulative = np.cumsum(drift + diffusion + jumps, axis=1)
    out = np.empty((paths, steps + 1))
    out[:, 0] = spot
    out[:, 1:] = spot * np.exp(cumulative)
    return out


def monte_carlo_european(
    spot: float,
    strike: float,
    rate: float,
    sigma: float,
    maturity: float,
    kind: str = "call",
    *,
    steps: int = 64,
    paths: int = 20000,
    seed: int = 0,
) -> MonteCarloResult:
    """Risk-neutral Monte Carlo price with antithetic variates."""

    _validate(spot, strike, rate, sigma, maturity)
    option = _kind(kind)
    if paths < 2:
        raise PricingError("paths must be at least 2 for antithetic sampling")
    half = paths // 2
    generator = np.random.default_rng(seed)
    dt = maturity / steps
    shocks = generator.standard_normal((half, steps))
    shocks = np.concatenate([shocks, -shocks], axis=0)
    drift = (rate - 0.5 * sigma**2) * dt
    terminal = spot * np.exp(np.sum(drift + sigma * np.sqrt(dt) * shocks, axis=1))
    payoff = np.maximum(terminal - strike, 0.0) if option == "call" else np.maximum(strike - terminal, 0.0)
    discounted = np.exp(-rate * maturity) * payoff
    price = float(discounted.mean())
    return MonteCarloResult(
        price=price,
        standard_error=float(discounted.std(ddof=1) / np.sqrt(discounted.size)),
        paths=int(discounted.size),
        steps=steps,
    )


def terminal_prices(
    spot: float, mu: float, sigma: float, maturity: float, *, paths: int, seed: int
) -> ArrayLike:
    """Terminal GBM prices only, for quick distribution checks."""

    return gbm_paths(spot, mu, sigma, maturity, steps=1, paths=paths, seed=seed)[:, -1]
