from pr_risk.patch import PatchLine, iter_changed_lines


def test_iter_changed_lines_extracts_added_line():
    patch = """diff --git a/include/widget.hpp b/include/widget.hpp
--- a/include/widget.hpp
+++ b/include/widget.hpp
@@ -1,0 +2 @@
+class Widget;
"""

    assert list(iter_changed_lines(patch)) == [
        PatchLine(
            file_path="include/widget.hpp",
            change_type="added",
            content="class Widget;",
            line_number=2,
        )
    ]


def test_iter_changed_lines_extracts_removed_line():
    patch = """diff --git a/src/widget.cpp b/src/widget.cpp
--- a/src/widget.cpp
+++ b/src/widget.cpp
@@ -1 +0,0 @@
-int old_value();
"""

    assert list(iter_changed_lines(patch)) == [
        PatchLine(
            file_path="src/widget.cpp",
            change_type="removed",
            content="int old_value();",
            line_number=1,
        )
    ]


def test_iter_changed_lines_tracks_current_file():
    patch = """diff --git a/src/widget.cpp b/src/widget.cpp
--- a/src/widget.cpp
+++ b/src/widget.cpp
@@ -1 +1 @@
-int old_value();
+int new_value();
"""

    assert list(iter_changed_lines(patch)) == [
        PatchLine("src/widget.cpp", "removed", "int old_value();", line_number=1),
        PatchLine("src/widget.cpp", "added", "int new_value();", line_number=1),
    ]


def test_iter_changed_lines_ignores_patch_metadata_lines():
    patch = """diff --git a/src/widget.cpp b/src/widget.cpp
index 1111111..2222222 100644
old mode 100644
new mode 100755
new file mode 100644
deleted file mode 100644
--- a/src/widget.cpp
+++ b/src/widget.cpp
@@ -1,0 +1 @@
+int value();
 context line
\\ No newline at end of file
"""

    assert list(iter_changed_lines(patch)) == [
        PatchLine("src/widget.cpp", "added", "int value();", line_number=1)
    ]


def test_iter_changed_lines_handles_multiple_files():
    patch = """diff --git a/src/widget.cpp b/src/widget.cpp
--- a/src/widget.cpp
+++ b/src/widget.cpp
@@ -1 +1 @@
-int old_value();
+int new_value();
diff --git a/include/widget.hpp b/include/widget.hpp
--- a/include/widget.hpp
+++ b/include/widget.hpp
@@ -1,0 +1 @@
+class Widget;
"""

    assert list(iter_changed_lines(patch)) == [
        PatchLine("src/widget.cpp", "removed", "int old_value();", line_number=1),
        PatchLine("src/widget.cpp", "added", "int new_value();", line_number=1),
        PatchLine("include/widget.hpp", "added", "class Widget;", line_number=1),
    ]


def test_iter_changed_lines_empty_patch_yields_no_lines():
    assert list(iter_changed_lines("")) == []


def test_iter_changed_lines_handles_path_with_spaces():
    patch = """diff --git a/src/file with spaces.cpp b/src/file with spaces.cpp
--- a/src/file with spaces.cpp
+++ b/src/file with spaces.cpp
@@ -1,0 +1 @@
+int value();
"""

    assert list(iter_changed_lines(patch)) == [
        PatchLine("src/file with spaces.cpp", "added", "int value();", line_number=1)
    ]


def test_iter_changed_lines_deleted_file_keeps_original_path():
    patch = """diff --git a/src/removed.cpp b/src/removed.cpp
deleted file mode 100644
--- a/src/removed.cpp
+++ /dev/null
@@ -1 +0,0 @@
-int removed();
"""

    assert list(iter_changed_lines(patch)) == [
        PatchLine("src/removed.cpp", "removed", "int removed();", line_number=1)
    ]


def test_iter_changed_lines_handles_path_containing_b_slash():
    patch = """diff --git a/dir b/widget.hpp b/dir b/widget.hpp
--- a/dir b/widget.hpp
+++ b/dir b/widget.hpp
@@ -10,0 +11,2 @@
+class Widget;
+void reset();
"""

    assert list(iter_changed_lines(patch)) == [
        PatchLine("dir b/widget.hpp", "added", "class Widget;", line_number=11),
        PatchLine("dir b/widget.hpp", "added", "void reset();", line_number=12),
    ]


def test_iter_changed_lines_handles_quoted_and_utf8_escaped_paths():
    patch = (
        'diff --git "a/include/caf\\303\\251 \\"quote\\".hpp" "b/include/caf\\303\\251 \\"quote\\".hpp"\n'
        '--- "a/include/caf\\303\\251 \\"quote\\".hpp"\n'
        '+++ "b/include/caf\\303\\251 \\"quote\\".hpp"\n'
        "@@ -4,1 +4,2 @@\n"
        "-class Old;\n"
        "+class New;\n"
        "+void open();\n"
    )

    assert list(iter_changed_lines(patch)) == [
        PatchLine('include/café "quote".hpp', "removed", "class Old;", line_number=4),
        PatchLine('include/café "quote".hpp', "added", "class New;", line_number=4),
        PatchLine('include/café "quote".hpp', "added", "void open();", line_number=5),
    ]


def test_iter_changed_lines_handles_renames_and_binary_files():
    patch = """diff --git a/include/old b/widget.hpp b/include/new b/widget.hpp
similarity index 85%
rename from include/old b/widget.hpp
rename to include/new b/widget.hpp
--- a/include/old b/widget.hpp
+++ b/include/new b/widget.hpp
@@ -3 +3 @@
-void old_api();
+void new_api();
diff --git a/assets/icon.png b/assets/icon.png
index 1111111..2222222 100644
Binary files a/assets/icon.png and b/assets/icon.png differ
diff --git a/src/pure_old.cpp b/src/pure_new.cpp
similarity index 100%
rename from src/pure_old.cpp
rename to src/pure_new.cpp
"""

    assert list(iter_changed_lines(patch)) == [
        PatchLine(
            "include/new b/widget.hpp",
            "removed",
            "void old_api();",
            line_number=3,
            old_file_path="include/old b/widget.hpp",
        ),
        PatchLine(
            "include/new b/widget.hpp",
            "added",
            "void new_api();",
            line_number=3,
            old_file_path="include/old b/widget.hpp",
        ),
    ]


def test_iter_changed_lines_copy_record_does_not_set_old_file_path():
    patch = """diff --git a/include/api.hpp b/docs/snippet.txt
similarity index 94%
copy from include/api.hpp
copy to docs/snippet.txt
--- a/include/api.hpp
+++ b/docs/snippet.txt
@@ -20,0 +21 @@
+int extra_fn(int y);
diff --git a/include/api.hpp b/include/api_v2.hpp
similarity index 94%
copy from include/api.hpp
copy to include/api_v2.hpp
--- a/include/api.hpp
+++ b/include/api_v2.hpp
@@ -20,0 +21 @@
+int extra_v2(int y);
"""

    assert list(iter_changed_lines(patch)) == [
        PatchLine(
            file_path="docs/snippet.txt",
            change_type="added",
            content="int extra_fn(int y);",
            line_number=21,
            old_file_path=None,
        ),
        PatchLine(
            file_path="include/api_v2.hpp",
            change_type="added",
            content="int extra_v2(int y);",
            line_number=21,
            old_file_path=None,
        ),
    ]


def test_iter_changed_lines_copy_with_special_paths_and_interleaved_renames():
    patch = r"""diff --git a/include/old.hpp b/docs/moved.md
similarity index 90%
rename from include/old.hpp
rename to docs/moved.md
--- a/include/old.hpp
+++ b/docs/moved.md
@@ -1 +1 @@
-void old_api();
+void moved_api();
diff --git a/include/dir b/api.hpp b/docs/dir b/copied snippet.txt
similarity index 92%
copy from include/dir b/api.hpp
copy to docs/dir b/copied snippet.txt
--- a/include/dir b/api.hpp
+++ b/docs/dir b/copied snippet.txt
@@ -10,0 +11 @@
+void copied_decl();
diff --git "a/include/tab\tapi.hpp" "b/docs/tab\tcopy.txt"
similarity index 95%
copy from "include/tab\tapi.hpp"
copy to "docs/tab\tcopy.txt"
--- "a/include/tab\tapi.hpp"
+++ "b/docs/tab\tcopy.txt"
@@ -1,0 +2 @@
+void quoted_copy();
diff --git a/include/after.hpp b/docs/after.md
similarity index 90%
rename from include/after.hpp
rename to docs/after.md
--- a/include/after.hpp
+++ b/docs/after.md
@@ -3 +3 @@
-void before_rename();
+void after_rename();
"""

    assert list(iter_changed_lines(patch)) == [
        PatchLine("docs/moved.md", "removed", "void old_api();", line_number=1, old_file_path="include/old.hpp"),
        PatchLine("docs/moved.md", "added", "void moved_api();", line_number=1, old_file_path="include/old.hpp"),
        PatchLine("docs/dir b/copied snippet.txt", "added", "void copied_decl();", line_number=11, old_file_path=None),
        PatchLine("docs/tab\tcopy.txt", "added", "void quoted_copy();", line_number=2, old_file_path=None),
        PatchLine("docs/after.md", "removed", "void before_rename();", line_number=3, old_file_path="include/after.hpp"),
        PatchLine("docs/after.md", "added", "void after_rename();", line_number=3, old_file_path="include/after.hpp"),
    ]
