---
hide:
    - navigation
---

# Community

EffUSIve is developed in the open. This page gathers ways to contribute, report
issues, and connect with the people maintaining the project.

## Core Developers

<div class="grid cards" markdown>

-   [:fontawesome-brands-github: **Samuel Le Meur-Diebolt**](https://github.com/sdiebolt)

    ---

    Postdoctoral researcher,
    [Cortexlab](https://www.ucl.ac.uk/brain-sciences/cortexlab).

</div>

## Contributing

We welcome contributions to EffUSIve. This guide will help you get started.

### Getting Started

1. Open an issue to discuss your idea or bug fix.
2. Fork the repository on GitHub.
3. Clone your fork locally.
4. Set up the development environment.
5. Make your changes.
6. Submit a pull request.

### Development Installation

EffUSIve depends on the MATLAB Engine for Python, so `uv sync` needs MATLAB R2024a
installed.

```bash
# Clone your fork
git clone https://github.com/confusius-tools/effusive.git
cd effusive

# Install with development dependencies
uv sync

# Run tests
just test

# Run pre-commit hooks
just pre-commit
```

### Code Style

- Use [ruff](https://docs.astral.sh/ruff/) for linting and formatting.
- Run pre-commits (e.g., using [prek](https://prek.j178.dev/)) and tests before
  committing.
- Add tests for new functionality.
- Update documentation as needed.

### Hardware Changes

There is no automated hardware test suite. If you change acquisition, storage or motor
code, say in the pull request which flows you ran on a Vantage system: run/stop,
freeze/resume, recording, crop, and z-stack.

### Documentation

Documentation is built and checked on GitHub Actions for every pull request. Pushes to
`main` deploy the `dev` documentation, and release tags deploy the released version as
`latest`.

To build and serve the docs locally:

```bash
just serve-docs
```

### Reporting Issues

If you find a bug or have a feature request:

1. Check if the issue already exists.
2. Create a new issue with a clear description.
3. Include steps to reproduce (for bugs).
4. Include the EffUSIve, MATLAB, Vantage and EchoFrame versions.

### Code of Conduct

This project follows the [Contributor Covenant Code of Conduct](https://github.com/confusius-tools/effusive/blob/main/CODE_OF_CONDUCT.md).
By participating, you are expected to uphold it.
