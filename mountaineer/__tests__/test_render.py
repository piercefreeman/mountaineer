from html.parser import HTMLParser
from typing import Callable

import pytest

from mountaineer.frontend import BuildMetadata
from mountaineer.render import (
    LinkAttribute,
    MetaAttribute,
    Metadata,
    ScriptAttribute,
    ThemeColorMeta,
    ViewportMeta,
)


@pytest.mark.parametrize(
    "metadata, expected_tags",
    [
        # Title
        (
            Metadata(
                title="MyTitle",
            ),
            ["<title>MyTitle</title>"],
        ),
        # Multiple links
        (
            Metadata(
                links=[
                    LinkAttribute(
                        rel="stylesheet",
                        href="/stylesheet1.css",
                    ),
                    LinkAttribute(
                        rel="stylesheet",
                        href="/stylesheet2.css",
                    ),
                ],
            ),
            [
                '<link rel="stylesheet" href="/stylesheet1.css" />',
                '<link rel="stylesheet" href="/stylesheet2.css" />',
            ],
        ),
        # Mixed meta tags
        (
            Metadata(
                metas=[
                    ThemeColorMeta(
                        color="#000000",
                    ),
                    ViewportMeta(
                        width="device-width",
                        initial_scale=1,
                        maximum_scale=2,
                        user_scalable=False,
                    ),
                ]
            ),
            [
                '<meta name="theme-color" content="#000000" />',
                '<meta name="viewport" content="width=device-width, initial-scale=1.0, maximum-scale=2.0, user-scalable=no" />',
            ],
        ),
        # Script tags
        (
            Metadata(
                scripts=[
                    ScriptAttribute(
                        src="/script1.js",
                    ),
                    ScriptAttribute(
                        src="/script2.js",
                        asynchronous=True,
                    ),
                    ScriptAttribute(
                        src="/script3.js",
                        defer=True,
                    ),
                    ScriptAttribute(
                        src="/script4.js",
                        optional_attributes={"test-attr": "test-value"},
                    ),
                ],
            ),
            [
                '<script src="/script1.js"></script>',
                '<script src="/script2.js" async></script>',
                '<script src="/script3.js" defer></script>',
                '<script src="/script4.js" test-attr="test-value"></script>',
            ],
        ),
        # Inline script tags
        (
            Metadata(
                scripts=[
                    ScriptAttribute(
                        inline="console.log('Hello, world!');",
                    ),
                    ScriptAttribute(
                        inline="alert('Test');",
                        asynchronous=True,
                    ),
                    ScriptAttribute(
                        inline="window.onload = function() {};",
                        defer=True,
                    ),
                    ScriptAttribute(
                        inline="var x = 1;",
                        optional_attributes={"type": "text/javascript"},
                    ),
                ],
            ),
            [
                "<script>console.log('Hello, world!');</script>",
                "<script async>alert('Test');</script>",
                "<script defer>window.onload = function() {};</script>",
                '<script type="text/javascript">var x = 1;</script>',
            ],
        ),
    ],
)
def test_build_header(metadata: Metadata, expected_tags: list[str]):
    assert metadata.build_header(build_metadata=None) == expected_tags


@pytest.mark.parametrize(
    "metadata, build_metadata, expected_tags",
    [
        # Test static file with matching SHA
        (
            Metadata(
                links=[
                    LinkAttribute(
                        rel="stylesheet",
                        href="/static/css/style.css",
                        add_static_sha=True,
                    )
                ]
            ),
            BuildMetadata(static_artifact_shas={"css/style.css": "abc123"}),
            ['<link rel="stylesheet" href="/static/css/style.css?sha=abc123" />'],
        ),
        # Test multiple static files with matching SHAs
        (
            Metadata(
                links=[
                    LinkAttribute(
                        rel="stylesheet",
                        href="/static/css/style.css",
                        add_static_sha=True,
                    ),
                    LinkAttribute(
                        rel="stylesheet",
                        href="/static/css/other.css",
                        add_static_sha=True,
                    ),
                ]
            ),
            BuildMetadata(
                static_artifact_shas={
                    "css/style.css": "abc123",
                    "css/other.css": "def456",
                }
            ),
            [
                '<link rel="stylesheet" href="/static/css/style.css?sha=abc123" />',
                '<link rel="stylesheet" href="/static/css/other.css?sha=def456" />',
            ],
        ),
        # Test static file without matching SHA (should not modify URL)
        (
            Metadata(
                links=[
                    LinkAttribute(
                        rel="stylesheet",
                        href="/static/css/nonexistent.css",
                        add_static_sha=True,
                    )
                ]
            ),
            BuildMetadata(static_artifact_shas={"css/style.css": "abc123"}),
            ['<link rel="stylesheet" href="/static/css/nonexistent.css" />'],
        ),
        # Test mix of static and non-static files
        (
            Metadata(
                links=[
                    LinkAttribute(
                        rel="stylesheet",
                        href="/static/css/style.css",
                        add_static_sha=True,
                    ),
                    LinkAttribute(
                        rel="stylesheet", href="/css/external.css", add_static_sha=True
                    ),
                ]
            ),
            BuildMetadata(static_artifact_shas={"css/style.css": "abc123"}),
            [
                '<link rel="stylesheet" href="/static/css/style.css?sha=abc123" />',
                '<link rel="stylesheet" href="/css/external.css" />',
            ],
        ),
        # Test with add_static_sha=False
        (
            Metadata(
                links=[
                    LinkAttribute(
                        rel="stylesheet",
                        href="/static/css/style.css",
                        add_static_sha=False,
                    )
                ]
            ),
            BuildMetadata(static_artifact_shas={"css/style.css": "abc123"}),
            ['<link rel="stylesheet" href="/static/css/style.css" />'],
        ),
        # Test with no build_metadata
        (
            Metadata(
                links=[
                    LinkAttribute(
                        rel="stylesheet",
                        href="/static/css/style.css",
                        add_static_sha=True,
                    )
                ]
            ),
            None,
            ['<link rel="stylesheet" href="/static/css/style.css" />'],
        ),
        # Test with existing query parameters
        (
            Metadata(
                links=[
                    LinkAttribute(
                        rel="stylesheet",
                        href="/static/css/style.css?v=1.0",
                        add_static_sha=True,
                    )
                ]
            ),
            BuildMetadata(static_artifact_shas={"css/style.css": "abc123"}),
            [
                '<link rel="stylesheet" href="/static/css/style.css?v=1.0&amp;sha=abc123" />'
            ],
        ),
        # Test with mixed attributes and SHA
        (
            Metadata(
                links=[
                    LinkAttribute(
                        rel="stylesheet",
                        href="/static/css/style.css",
                        add_static_sha=True,
                        optional_attributes={
                            "media": "screen",
                            "crossorigin": "anonymous",
                        },
                    )
                ]
            ),
            BuildMetadata(static_artifact_shas={"css/style.css": "abc123"}),
            [
                '<link rel="stylesheet" href="/static/css/style.css?sha=abc123" media="screen" crossorigin="anonymous" />'
            ],
        ),
    ],
)
def test_build_header_with_sha(
    metadata: Metadata, build_metadata: BuildMetadata | None, expected_tags: list[str]
):
    """
    Test the SHA addition logic for static files in the build_header method.

    """
    assert metadata.build_header(build_metadata=build_metadata) == expected_tags


COMPLEX_METADATA = Metadata(
    title="MyTitle",
    links=[
        LinkAttribute(
            rel="stylesheet",
            href="/stylesheet1.css",
        )
    ],
    metas=[
        MetaAttribute(
            name="theme-color",
            content="#000000",
        )
    ],
    scripts=[
        ScriptAttribute(
            src="/script1.js",
        )
    ],
)


@pytest.mark.parametrize(
    "metadatas, expected_metadata",
    [
        # A complex metadata definition should always echo its own definition
        ([COMPLEX_METADATA], COMPLEX_METADATA),
        # We shouldn't end up with duplicates
        (
            [
                COMPLEX_METADATA,
                COMPLEX_METADATA,
            ],
            COMPLEX_METADATA,
        ),
        # Test a simple merge of two different values on the same property
        (
            [
                Metadata(
                    links=[
                        LinkAttribute(
                            rel="stylesheet",
                            href="/stylesheet1.css",
                        )
                    ]
                ),
                Metadata(
                    links=[
                        LinkAttribute(
                            rel="stylesheet",
                            href="/stylesheet2.css",
                        )
                    ]
                ),
            ],
            Metadata(
                links=[
                    LinkAttribute(
                        rel="stylesheet",
                        href="/stylesheet1.css",
                    ),
                    LinkAttribute(
                        rel="stylesheet",
                        href="/stylesheet2.css",
                    ),
                ]
            ),
        ),
        # The first specified header should win.
        (
            [
                Metadata(title="Primary"),
                Metadata(title="Secondary"),
            ],
            Metadata(title="Primary"),
        ),
    ],
)
def test_merge_metadatas(metadatas: list[Metadata], expected_metadata: Metadata):
    metadata = metadatas[0]
    for other_metadata in metadatas[1:]:
        metadata = metadata.merge(other_metadata)

    assert metadata == expected_metadata


def test_script_attribute_requires_src_or_inline():
    """Test that ScriptAttribute requires either src or inline."""
    with pytest.raises(ValueError, match="Either 'src' or 'inline' must be provided"):
        ScriptAttribute()


def test_script_attribute_cannot_have_both_src_and_inline():
    """Test that ScriptAttribute cannot have both src and inline."""
    with pytest.raises(ValueError, match="Cannot specify both 'src' and 'inline'"):
        ScriptAttribute(src="/script.js", inline="console.log('test');")


@pytest.mark.parametrize(
    "initial_url,new_sha,expected_url",
    [
        # No existing query parameters
        ("https://example.com/path", "abc123", "https://example.com/path?sha=abc123"),
        # Has existing sha parameter
        (
            "https://example.com/path?sha=old123",
            "new456",
            "https://example.com/path?sha=new456",
        ),
        # Has other query parameters but no sha
        (
            "https://example.com/path?param1=value1&param2=value2",
            "def789",
            "https://example.com/path?param1=value1&param2=value2&sha=def789",
        ),
        # Has multiple query parameters including sha
        (
            "https://example.com/path?param1=value1&sha=old123&param2=value2",
            "ghi012",
            "https://example.com/path?param1=value1&sha=ghi012&param2=value2",
        ),
        # URL with special characters
        (
            "https://example.com/path?param=special+value&sha=old",
            "jkl345",
            "https://example.com/path?param=special+value&sha=jkl345",
        ),
        # URL with fragment
        (
            "https://example.com/path?param=value#fragment",
            "mno678",
            "https://example.com/path?param=value&sha=mno678#fragment",
        ),
        # URL with empty query string
        ("https://example.com/path?", "pqr901", "https://example.com/path?sha=pqr901"),
        # URL with port number
        (
            "https://example.com:8080/path?param=value",
            "stu234",
            "https://example.com:8080/path?param=value&sha=stu234",
        ),
    ],
)
def test_link_attribute_set_sha(initial_url, new_sha, expected_url):
    link = LinkAttribute(rel="test", href=initial_url)
    link.set_sha(new_sha)
    assert link.href == expected_url


class _HeadParser(HTMLParser):
    """
    Collects what a browser would see in the head: each element with its attributes,
    and the text inside of it.

    """

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.elements: list[tuple[str, dict[str, str | None]]] = []
        self.text: list[str] = []

    def handle_starttag(self, tag, attrs):
        self.elements.append((tag, dict(attrs)))

    def handle_data(self, data):
        self.text.append(data)


def _parse_head(metadata: Metadata):
    parser = _HeadParser()
    parser.feed("\n".join(metadata.build_header(build_metadata=None)))
    parser.close()
    return parser.elements, "".join(parser.text).strip()


HOSTILE_VALUES = [
    "</title><script>alert(1)</script>",
    '"><script>alert(1)</script>',
    "'><img src=x onerror=alert(1)>",
    '" onload="alert(1)',
    "Tom & Jerry <3 \"quotes\" 'single'",
]


@pytest.mark.parametrize("value", HOSTILE_VALUES)
def test_build_header_treats_title_as_text(value: str):
    """
    Whatever string ends up in the title should be displayed as the title, and
    never be able to add tags of its own to the page.

    """
    elements, text = _parse_head(Metadata(title=value))

    assert elements == [("title", {})]
    assert text == value


@pytest.mark.parametrize("value", HOSTILE_VALUES)
def test_build_header_treats_attribute_values_as_text(value: str):
    """
    Attribute values should arrive in the page as the exact value that was given,
    without being able to close their attribute or tag.

    """
    elements, text = _parse_head(
        Metadata(
            metas=[
                MetaAttribute(
                    name=value,
                    content=value,
                    optional_attributes={"property": value},
                )
            ],
            links=[
                LinkAttribute(
                    rel=value,
                    href=value,
                    optional_attributes={"media": value},
                    add_static_sha=False,
                )
            ],
            scripts=[
                ScriptAttribute(
                    src=value,
                    optional_attributes={"data-value": value},
                )
            ],
        )
    )

    assert elements == [
        ("meta", {"name": value, "content": value, "property": value}),
        ("script", {"src": value, "data-value": value}),
        ("link", {"rel": value, "href": value, "media": value}),
    ]
    assert text == ""


@pytest.mark.parametrize(
    "attribute_name",
    [
        'x="1" onload',
        "onload=alert(1) data-x",
        "x><script>alert(1)</script",
        "",
        "data-'quoted'",
    ],
)
@pytest.mark.parametrize(
    "build_metadata",
    [
        lambda name: Metadata(
            metas=[MetaAttribute(name="a", optional_attributes={name: "value"})]
        ),
        lambda name: Metadata(
            links=[LinkAttribute(rel="a", href="/b", optional_attributes={name: "v"})]
        ),
        lambda name: Metadata(
            scripts=[ScriptAttribute(src="/a.js", optional_attributes={name: "v"})]
        ),
        lambda name: Metadata(
            scripts=[ScriptAttribute(inline="1", optional_attributes={name: "v"})]
        ),
    ],
    ids=["meta", "link", "script-src", "script-inline"],
)
def test_build_header_rejects_invalid_attribute_names(
    build_metadata: Callable[[str], Metadata],
    attribute_name: str,
):
    """
    Attribute names can't be escaped, so names that aren't valid in HTML are refused
    instead of being written into the page.

    """
    with pytest.raises(ValueError):
        build_metadata(attribute_name).build_header(build_metadata=None)


@pytest.mark.parametrize(
    "inline",
    [
        'var message = "</script><script>alert(1)</script>";',
        'var message = "</SCRIPT ><img src=x onerror=alert(1)>";',
        'var message = "<!-- <script>"; var other = "</script>";',
    ],
)
def test_build_header_keeps_inline_script_in_one_element(inline: str):
    """
    The content of an inline script stays JavaScript, but strings inside of it
    shouldn't be able to end the script element early.

    """
    elements, text = _parse_head(Metadata(scripts=[ScriptAttribute(inline=inline)]))

    assert elements == [("script", {})]
    # Only a backslash is added, which leaves the value of the JS strings unchanged
    assert text.replace("<\\", "<") == inline
