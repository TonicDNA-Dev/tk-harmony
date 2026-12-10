"""
Publish plugin for Toon Boom Harmony templates (.tpl folders), with tagging.

Hook setting::

    hook: "{self}/publish_file.py:{engine}/tk-multi-publish2/basic/publish_tpl.py"
"""

import os
import shutil

import sgtk
from sgtk.platform.qt import QtCore, QtGui


HookBaseClass = sgtk.get_hook_baseclass()


class HarmonyTemplatePublishPlugin(HookBaseClass):
    """
    Publishes a single Harmony .tpl folder and tags the resulting PublishedFile.
    """

    @property
    def name(self):
        return "Publish Harmony Template"

    @property
    def description(self):
        return (
            "Publishes this <b>.tpl</b> folder to Flow Production Tracking. If a "
            "publish template is configured, the folder is copied there first. "
            "Select this task to add tags."
        )

    @property
    def settings(self):
        base_settings = super(HarmonyTemplatePublishPlugin, self).settings or {}
        base_settings.update(
            {
                "Publish Template": {
                    "type": "template",
                    "default": None,
                    "description": "Template path for published .tpl folders. "
                    "If not set, the folder is published in place.",
                },
                "Tags": {
                    "type": "list",
                    "default": [],
                    "description": "Names of the tags to apply to the publish.",
                },
            }
        )
        return base_settings

    @property
    def item_filters(self):
        return ["harmony.template"]

    def accept(self, settings, item):
        return {"accepted": True, "checked": True}

    # ------------------------------------------------------------------ UI

    def create_settings_widget(self, parent, items=None):
        widget = QtGui.QWidget(parent)
        layout = QtGui.QVBoxLayout(widget)

        layout.addWidget(QtGui.QLabel("Tags", widget))

        widget.tag_list = QtGui.QListWidget(widget)
        layout.addWidget(widget.tag_list)

        row = QtGui.QHBoxLayout()
        widget.new_tag = QtGui.QLineEdit(widget)
        widget.new_tag.setPlaceholderText("New tag name")
        add_button = QtGui.QPushButton("Add tag", widget)
        add_button.setAutoDefault(False)
        row.addWidget(widget.new_tag)
        row.addWidget(add_button)
        layout.addLayout(row)

        widget.hint = QtGui.QLabel(widget)
        widget.hint.setWordWrap(True)
        layout.addWidget(widget.hint)

        # True once the user changes something, so that merely selecting
        # several templates never overwrites their individual tags
        widget.tags_dirty = False

        try:
            tags = self.parent.shotgun.find(
                "Tag",
                [["sg_subtag", "is", "VFX"]],
                ["name", "sg_subtag"],
                order=[{"field_name": "name", "direction": "asc"}],
            )
        except Exception as e:
            self.logger.warning("Could not load existing tags: %s" % e)
            tags = []

        for tag in tags:
            if tag.get("name"):
                self._add_tag_row(widget, tag["name"], checked=False)

        def mark_dirty(*args):
            widget.tags_dirty = True

        widget.tag_list.itemChanged.connect(mark_dirty)
        add_button.clicked.connect(lambda *args: self._add_typed_tag(widget))
        widget.new_tag.returnPressed.connect(lambda: self._add_typed_tag(widget))

        return widget

    def get_ui_settings(self, widget, items=None):
        # keep a name that was typed but not yet added with the button
        self._add_typed_tag(widget)

        if not widget.tags_dirty:
            return {}

        checked = []
        for row in range(widget.tag_list.count()):
            entry = widget.tag_list.item(row)
            if entry.checkState() == QtCore.Qt.Checked:
                checked.append(entry.text())
        return {"Tags": checked}

    def set_ui_settings(self, widget, tasks_settings, items=None):
        tag_sets = [set(s.get("Tags") or []) for s in tasks_settings]
        common = set.intersection(*tag_sets) if tag_sets else set()
        every = set.union(*tag_sets) if tag_sets else set()

        widget.tag_list.blockSignals(True)
        try:
            for row in range(widget.tag_list.count()):
                widget.tag_list.item(row).setCheckState(QtCore.Qt.Unchecked)
            # includes new tags that don't exist in the database yet
            for name in sorted(every):
                entry = self._find_tag_row(widget, name) or self._add_tag_row(
                    widget, name, checked=False
                )
                if name in common:
                    entry.setCheckState(QtCore.Qt.Checked)
        finally:
            widget.tag_list.blockSignals(False)

        widget.new_tag.clear()
        widget.tags_dirty = False
        if common != every:
            widget.hint.setText(
                "The selected templates have different tags. Only shared tags "
                "are checked, and any change replaces the tags on all of them."
            )
        else:
            widget.hint.setText("New tags are created when you publish.")

    def _find_tag_row(self, widget, name):
        for row in range(widget.tag_list.count()):
            entry = widget.tag_list.item(row)
            if entry.text().lower() == name.lower():
                return entry
        return None

    def _add_tag_row(self, widget, name, checked):
        entry = QtGui.QListWidgetItem(name)
        entry.setFlags(entry.flags() | QtCore.Qt.ItemIsUserCheckable)
        entry.setCheckState(QtCore.Qt.Checked if checked else QtCore.Qt.Unchecked)
        widget.tag_list.addItem(entry)
        return entry

    def _add_typed_tag(self, widget):
        name = widget.new_tag.text().strip()
        if not name:
            return

        entry = self._find_tag_row(widget, name)
        if entry is None:
            entry = self._add_tag_row(widget, name, checked=False)
        entry.setCheckState(QtCore.Qt.Checked)
        widget.tag_list.scrollToItem(entry)
        widget.new_tag.clear()
        widget.tags_dirty = True

    # ------------------------------------------------------------- publish

    def validate(self, settings, item):
        source = item.properties.get("tpl_source_path")
        if not source or not os.path.isdir(source):
            raise Exception("Template folder not found: %s" % source)
        if not os.listdir(source):
            raise Exception("Template folder is empty: %s" % source)

        self._prepare(settings, item)
        self.logger.info(
            "Will publish version %s to: %s"
            % (item.properties["publish_version"], item.properties["publish_path"])
        )
        return True

    def publish(self, settings, item):
        # resolve again in case anything changed since validation
        self._prepare(settings, item)

        # resolve tags before copying, so a permissions error leaves no files
        tags = self._resolve_tags(settings["Tags"].value or [])
        item.properties["publish_fields"] = {"tags": tags} if tags else {}

        super(HarmonyTemplatePublishPlugin, self).publish(settings, item)

    def _prepare(self, settings, item):
        """
        Sets the properties the base file publisher reads when registering.
        """
        source = os.path.normpath(item.properties["tpl_source_path"])
        folder_name = os.path.basename(source)

        item.properties["path"] = _to_storage_root_path(source, self.parent.sgtk)
        item.properties["publish_name"] = folder_name

        version = self._next_version(item, folder_name)
        publish_path = item.properties["path"]

        template_name = settings["Publish Template"].value
        if template_name:
            template = self.parent.engine.get_template_by_name(template_name)
            if not template:
                raise Exception("Publish template '%s' not found." % template_name)

            fields = self._context_fields(item.context, template)
            fields["tpl_name"] = os.path.splitext(folder_name)[0]
            fields["version"] = version
            publish_path = template.apply_fields(fields)

            # skip over folders left on disk without a matching publish
            while os.path.exists(publish_path):
                if "version" not in template.keys:
                    raise Exception("Already exists: %s" % publish_path)
                version += 1
                fields["version"] = version
                publish_path = template.apply_fields(fields)

        item.properties["publish_version"] = version
        item.properties["publish_path"] = publish_path

    def _context_fields(self, context, template):
        try:
            return context.as_template_fields(template, validate=True)
        except sgtk.TankError:
            entity = context.task or context.entity or context.project
            self.parent.sgtk.create_filesystem_structure(entity["type"], entity["id"])
            return context.as_template_fields(template, validate=True)

    def _next_version(self, item, publish_name):
        context = item.context
        publishes = self.parent.shotgun.find(
            "PublishedFile",
            [
                ["project", "is", context.project],
                ["entity", "is", context.entity or context.project],
                ["name", "is", publish_name],
                [
                    "published_file_type.PublishedFileType.code",
                    "is",
                    item.properties["publish_type"],
                ],
            ],
            ["version_number"],
        )
        return max([p.get("version_number") or 0 for p in publishes] + [0]) + 1

    def _resolve_tags(self, names):
        """
        Turns tag names into Tag entity links, creating any that don't exist.
        """
        shotgun = self.parent.shotgun
        links = []
        for name in names:
            tag = shotgun.find_one("Tag", [["name", "is", name]])
            if not tag:
                self.logger.info("Creating tag: %s" % name)
                tag = shotgun.create("Tag", {"name": name, "sg_subtag": "VFX"})
            links.append({"type": "Tag", "id": tag["id"]})
        return links

    # The base publisher copies single files. A .tpl is a folder, so override
    # both of its copy entry points (which one runs depends on the version).
    def _copy_to_publish(self, settings, item):
        self._copy_tpl(item)

    def _copy_work_to_publish(self, settings, item):
        self._copy_tpl(item)

    def _copy_tpl(self, item):
        source = item.properties["tpl_source_path"]
        target = item.properties["publish_path"]

        # publishing in place
        if target == item.properties["path"]:
            return

        # never overwrite (or, on failure, delete) an existing folder
        if os.path.exists(target):
            raise Exception("Already exists: %s" % target)

        self.logger.info("Copying template to: %s" % target)
        try:
            shutil.copytree(source, target)
        except Exception:
            # don't leave a half copied template behind
            if os.path.isdir(target):
                shutil.rmtree(target, ignore_errors=True)
            raise


def _to_storage_root_path(path, tk=None):
    """
    Convert Harmony's resolved path back to the configured Toolkit root path.

    Harmony can report a subst drive path as its real filesystem location, for
    example a OneDrive user folder. Toolkit templates and publishes should use
    the configured storage root instead.
    """

    if not path or not tk:
        return path

    try:
        storage_roots = tk.pipeline_configuration.get_data_roots()
    except Exception:
        return path

    try:
        project_disk_name = tk.pipeline_configuration.get_project_disk_name()
    except Exception:
        project_disk_name = None

    normalized_path = sgtk.util.ShotgunPath.normalize(path)
    path_lower = normalized_path.lower()

    for root_path in storage_roots.values():
        if not root_path:
            continue

        root_path = sgtk.util.ShotgunPath.normalize(root_path)
        root_lower = root_path.lower().rstrip("\\/")

        if path_lower == root_lower or path_lower.startswith(root_lower + os.path.sep):
            return normalized_path

        if project_disk_name:
            project_marker = os.path.sep + project_disk_name.lower() + os.path.sep
            marker_index = path_lower.find(project_marker)
            if marker_index != -1:
                relative_path = normalized_path[marker_index + 1 :]
                return sgtk.util.ShotgunPath.normalize(
                    os.path.join(root_path, relative_path)
                )

    return normalized_path