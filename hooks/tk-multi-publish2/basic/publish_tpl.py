"""
Publish plugin for Toon Boom Harmony templates (.tpl folders), with Asset task selection.

Hook setting::

    hook: "{self}/publish_file.py:{engine}/tk-multi-publish2/basic/publish_tpl.py"

Plugin settings::

    Asset ID: 1234    # Asset whose tasks can be published to
"""

import os
import re
import shutil

import sgtk
from sgtk.platform.qt import QtCore, QtGui


HookBaseClass = sgtk.get_hook_baseclass()

ASSET_TPL_PUBLISH_TEMPLATE = "harmony_asset_tpl_publish"


class HarmonyTemplatePublishPlugin(HookBaseClass):
    """
    Publishes a single Harmony .tpl folder to a task on the configured Asset.
    """

    @property
    def name(self):
        return "Publish Harmony Template"

    @property
    def description(self):
        return (
            "Publishes this <b>.tpl</b> folder to Flow Production Tracking. If a "
            "publish template is configured, the folder is copied there first. "
            "Select this item to choose a task."
        )

    @property
    def settings(self):
        base_settings = super(HarmonyTemplatePublishPlugin, self).settings or {}
        base_settings.update(
            {
                "Publish Template": {
                    "type": "template",
                    "default": None,
                    "description": "Fallback template path for published .tpl folders "
                    "when not using harmony_asset_tpl_publish. If not set, the "
                    "folder is published in place.",
                },
                "Asset ID": {
                    "type": "int",
                    "default": 0,
                    "description": "ID of the Asset whose tasks can be "
                    "published to.",
                },
                "task_id": {
                    "type": "int",
                    "default": 0,
                    "description": "Selected existing Task ID (set by the UI).",
                },
                "task_name": {
                    "type": "str",
                    "default": "",
                    "description": "Selected Task name (set by the UI).",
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

        widget.title = QtGui.QLabel("Task", widget)
        layout.addWidget(widget.title)

        widget.task_list = QtGui.QListWidget(widget)
        widget.task_list.setSelectionMode(QtGui.QAbstractItemView.SingleSelection)
        layout.addWidget(widget.task_list)

        row = QtGui.QHBoxLayout()
        widget.new_task = QtGui.QLineEdit(widget)
        widget.new_task.setPlaceholderText("New task name")
        widget.add_button = QtGui.QPushButton("Add task", widget)
        widget.add_button.setAutoDefault(False)
        row.addWidget(widget.new_task)
        row.addWidget(widget.add_button)
        layout.addLayout(row)

        widget.hint = QtGui.QLabel("", widget)
        widget.hint.setWordWrap(True)
        layout.addWidget(widget.hint)

        widget.selected_id = 0
        widget.selected_name = ""
        widget._changed = False
        widget._updating = False

        widget.task_list.itemChanged.connect(
            lambda entry: self._on_item_changed(widget, entry)
        )
        widget.add_button.clicked.connect(lambda *args: self._add_typed_task(widget))
        widget.new_task.returnPressed.connect(lambda: self._add_typed_task(widget))

        return widget

    def get_ui_settings(self, widget, items=None):
        self._add_typed_task(widget)
        # if nothing was touched, keep each item's own selection
        if not widget._changed:
            return {}
        return {
            "task_id": widget.selected_id,
            "task_name": widget.selected_name,
        }

    def set_ui_settings(self, widget, tasks_settings, items=None):
        # the Asset ID is only known here, so the list is filled here
        asset_id = tasks_settings[0].get("Asset ID") if tasks_settings else 0
        self._load_tasks(widget, asset_id)

        selections = {
            (s.get("task_id") or 0, (s.get("task_name") or "").strip())
            for s in tasks_settings
        }
        # show nothing as checked if the selected items disagree
        task_id, name = selections.pop() if len(selections) == 1 else (0, "")

        widget._updating = True
        try:
            entry = None
            if task_id:
                entry = self._find_row_by_id(widget, task_id)
            elif name:
                # a new task which has not been created yet
                entry = self._find_row_by_name(widget, name)
                if entry is None:
                    entry = self._add_task_row(widget, name, 0, name)
            self._check_only(widget, entry)
        finally:
            widget._updating = False

        widget._changed = False
        widget.new_task.clear()

    def _load_tasks(self, widget, asset_id):
        asset = None
        tasks = []
        message = "New tasks are created when you publish."

        try:
            if not asset_id:
                message = "Set 'Asset ID' in this plugin's settings."
            else:
                asset = self._find_asset(asset_id)
                if not asset:
                    message = "No Asset found with ID %s." % asset_id
                else:
                    tasks = self.parent.shotgun.find(
                        "Task",
                        [["entity", "is", {"type": "Asset", "id": asset["id"]}]],
                        ["content"],
                        order=[{"field_name": "content", "direction": "asc"}],
                    )
        except Exception as e:
            asset = None
            message = "Could not load tasks: %s" % e
            self.logger.warning(message)

        widget._updating = True
        try:
            widget.task_list.clear()
            for task in tasks:
                self._add_task_row(widget, task["content"], task["id"], task["content"])
        finally:
            widget._updating = False

        widget.title.setText(
            "Task for %s" % asset["code"] if asset else "Task"
        )
        widget.hint.setText(message)
        widget.new_task.setEnabled(bool(asset))
        widget.add_button.setEnabled(bool(asset))

    def _add_task_row(self, widget, label, task_id, name):
        entry = QtGui.QListWidgetItem(label)
        entry.setFlags(entry.flags() | QtCore.Qt.ItemIsUserCheckable)
        entry.setCheckState(QtCore.Qt.Unchecked)
        entry.setData(QtCore.Qt.UserRole, task_id)
        entry.setData(QtCore.Qt.UserRole + 1, name)
        widget.task_list.addItem(entry)
        return entry

    def _find_row_by_id(self, widget, task_id):
        for row in range(widget.task_list.count()):
            entry = widget.task_list.item(row)
            if entry.data(QtCore.Qt.UserRole) == task_id:
                return entry
        return None

    def _find_row_by_name(self, widget, name):
        for row in range(widget.task_list.count()):
            entry = widget.task_list.item(row)
            if entry.data(QtCore.Qt.UserRole + 1).lower() == name.lower():
                return entry
        return None

    def _check_only(self, widget, checked_entry):
        """
        Checks the given row (or none) and records it as the selection.
        Callers must set widget._updating first.
        """
        checked_row = -1
        if checked_entry is not None:
            checked_row = widget.task_list.row(checked_entry)

        for row in range(widget.task_list.count()):
            state = QtCore.Qt.Checked if row == checked_row else QtCore.Qt.Unchecked
            widget.task_list.item(row).setCheckState(state)

        if checked_entry is None:
            widget.selected_id = 0
            widget.selected_name = ""
        else:
            widget.selected_id = checked_entry.data(QtCore.Qt.UserRole)
            widget.selected_name = checked_entry.data(QtCore.Qt.UserRole + 1)
            widget.task_list.scrollToItem(checked_entry)

    def _on_item_changed(self, widget, changed_item):
        if widget._updating:
            return

        widget._updating = True
        try:
            checked = changed_item.checkState() == QtCore.Qt.Checked
            self._check_only(widget, changed_item if checked else None)
            widget._changed = True
        finally:
            widget._updating = False

    def _add_typed_task(self, widget):
        name = widget.new_task.text().strip()
        if not name:
            return

        widget._updating = True
        try:
            entry = self._find_row_by_name(widget, name)
            if entry is None:
                entry = self._add_task_row(widget, name, 0, name)
            self._check_only(widget, entry)
            widget._changed = True
        finally:
            widget._updating = False

        widget.new_task.clear()

    # ------------------------------------------------------------- publish

    def validate(self, settings, item):
        source = item.properties.get("tpl_source_path")
        if not source or not os.path.isdir(source):
            raise Exception("Template folder not found: %s" % source)
        if not os.listdir(source):
            raise Exception("Template folder is empty: %s" % source)

        has_asset_task = any(self._selected_task(settings))
        target_context = item.context

        if has_asset_task:
            task_context = self._task_context(settings, create=False)
            if task_context is None:
                # Path can't be resolved until the new task is created at publish time
                self.logger.info(
                    "Task '%s' will be created on publish."
                    % self._selected_task(settings)[1]
                )
                return True
            target_context = task_context

        self._prepare(settings, item, target_context, is_asset_task=has_asset_task)
        self.logger.info("Will publish to: %s" % item.properties["publish_path"])
        return True

    def publish(self, settings, item):
        original_context = item.context
        has_asset_task = any(self._selected_task(settings))
        publish_context = original_context

        if has_asset_task:
            publish_context = self._task_context(settings, create=True)
            if publish_context.task:
                self.parent.sgtk.create_filesystem_structure(
                    "Task", publish_context.task["id"]
                )

        # Resolve paths using publish_context without mutating original_context
        self._prepare(settings, item, publish_context, is_asset_task=has_asset_task)

        # Temporarily bind publish_context during base publish registration, then restore
        # original_context so the source shot/item context is never mangled.
        item.context = publish_context
        try:
            super(HarmonyTemplatePublishPlugin, self).publish(settings, item)
        finally:
            item.context = original_context

    def _resolve_template(self, settings, is_asset_task):
        """
        Resolves the target SGTK template for this publish.
        Uses 'harmony_asset_tpl_publish' when publishing to an Asset task.
        """
        if is_asset_task:
            asset_template = self.parent.engine.get_template_by_name(
                ASSET_TPL_PUBLISH_TEMPLATE
            )
            if asset_template:
                return asset_template
            self.logger.warning(
                "Template '%s' not found; falling back to 'Publish Template' setting."
                % ASSET_TPL_PUBLISH_TEMPLATE
            )

        template_name = settings["Publish Template"].value
        if not template_name:
            return None

        template = self.parent.engine.get_template_by_name(template_name)
        if not template:
            raise Exception("Publish template '%s' not found." % template_name)
        return template

    def _prepare(self, settings, item, target_context, is_asset_task=False):
        """
        Sets the properties the base file publisher reads when registering.
        Does not mutate item.context.
        """
        source = os.path.normpath(item.properties["tpl_source_path"])
        folder_name = os.path.basename(source)

        item.properties["path"] = _to_storage_root_path(source, self.parent.sgtk)
        item.properties["publish_name"] = folder_name

        publish_path = item.properties["path"]
        template = self._resolve_template(settings, is_asset_task)

        if template:
            fields = self._context_fields(target_context, template)
            fields["tpl_name"] = os.path.splitext(folder_name)[0]
            publish_path = template.apply_fields(fields)

            if os.path.exists(publish_path):
                raise Exception("Already exists: %s" % publish_path)

        item.properties["publish_path"] = publish_path

    def _context_fields(self, context, template):
        try:
            fields = context.as_template_fields(template)
        except sgtk.TankError:
            entity = context.task or context.entity or context.project
            self.parent.sgtk.create_filesystem_structure(entity["type"], entity["id"])
            fields = context.as_template_fields(template)

        # A task with no pipeline step may get no folder from the schema, so
        # Toolkit can't read {Task} from disk. Use the task name instead, with
        # the same character cleanup Toolkit applies to folder names.
        if context.task and "Task" in template.keys and not fields.get("Task"):
            fields["Task"] = re.sub(r"[^\w\.-]", "-", context.task["name"])

        return fields

    def _selected_task(self, settings):
        task_id = settings["task_id"].value or 0
        name = (settings["task_name"].value or "").strip()
        return task_id, name

    def _find_asset(self, asset_id):
        return self.parent.shotgun.find_one(
            "Asset", [["id", "is", asset_id]], ["code", "project"]
        )

    def _task_context(self, settings, create):
        """
        Returns the context of the selected Task under the configured Asset. A
        new task is created if "create" is True, otherwise None is returned.
        """
        shotgun = self.parent.shotgun
        task_id, name = self._selected_task(settings)
        asset_id = settings["Asset ID"].value

        asset = self._find_asset(asset_id) if asset_id else None
        if not asset:
            raise Exception("No Asset found for 'Asset ID': %s" % asset_id)
        asset_link = {"type": "Asset", "id": asset["id"]}

        filters = [["entity", "is", asset_link]]
        if task_id:
            filters.append(["id", "is", task_id])
        else:
            filters.append(["content", "is", name])
        task = shotgun.find_one("Task", filters)

        if not task:
            if task_id:
                raise Exception(
                    "Task '%s' is no longer on Asset %s." % (name, asset["code"])
                )
            if not create:
                return None
            self.logger.info("Creating task: %s" % name)
            task = shotgun.create(
                "Task",
                {
                    "content": name,
                    "entity": asset_link,
                    "project": asset["project"],
                    "sg_status_list": "na",
                },
            )

        return self.parent.sgtk.context_from_entity("Task", task["id"])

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