# -*- coding: utf-8 -*-
"""
Create Assembly
Create assemblies and automatically align origins from erection marks
"""
__title__ = 'Create\nAssembly'
__doc__ = 'Create assemblies and automatically align their origins from erection marks'

import clr
import os
import assembly_align
clr.AddReference("RevitAPI")
clr.AddReference("RevitAPIUI")
clr.AddReference("PresentationCore")
clr.AddReference("PresentationFramework")
clr.AddReference("WindowsBase")
clr.AddReference("System.Xaml")

from Autodesk.Revit.DB import *
from Autodesk.Revit.UI import *
from pyrevit import script, forms
import System
from System.Windows.Markup import XamlReader
from System.Windows import Window
from System.IO import StreamReader
from System.Collections.ObjectModel import ObservableCollection
from collections import defaultdict

doc = __revit__.ActiveUIDocument.Document
uidoc = __revit__.ActiveUIDocument
output = script.get_output()


# ==============================================================================
# DATA CLASSES
# ==============================================================================

class CommentGroup(object):
    """Represents a group of walls with the same comment"""
    def __init__(self, comment, count):
        self.Comment = comment if comment else "<No Comment>"
        self.Count = count
        self._isSelected = False
        self.on_change = None
    
    @property
    def IsSelected(self):
        return self._isSelected
    
    @IsSelected.setter
    def IsSelected(self, value):
        if self._isSelected != value:
            self._isSelected = value
            if self.on_change is not None:
                self.on_change()


class WallData(object):
    """Represents a wall with its properties"""
    def __init__(self, wall):
        self.Wall = wall
        self.WallId = str(wall.Id.IntegerValue)
        self._isSelected = False
        self.on_change = None
        
        # Get wall comment
        comment_param = wall.get_Parameter(BuiltInParameter.ALL_MODEL_INSTANCE_COMMENTS)
        self.Comment = comment_param.AsString() if comment_param and comment_param.AsString() else "<No Comment>"
        
        # Get wall type
        wall_type = doc.GetElement(wall.GetTypeId())
        self.WallType = wall_type.get_Parameter(BuiltInParameter.SYMBOL_NAME_PARAM).AsString() if wall_type else "Unknown"
        
        # Get level
        level_param = wall.get_Parameter(BuiltInParameter.WALL_BASE_CONSTRAINT)
        self.Level = level_param.AsValueString() if level_param else "Unknown"
        
        # Get length in meters
        length_param = wall.get_Parameter(BuiltInParameter.CURVE_ELEM_LENGTH)
        if length_param:
            length_ft = length_param.AsDouble()
            self.Length = "{:.2f}".format(length_ft * 0.3048)
        else:
            self.Length = "0.00"
        
        # Count hosted elements
        self.HostedCount = self.CountHostedElements()
        self.CanCreate = wall.AssemblyInstanceId == ElementId.InvalidElementId
        self.AssemblyStatus = "Ready" if self.CanCreate else "Already assembled"
    
    @property
    def IsSelected(self):
        return self._isSelected
    
    @IsSelected.setter
    def IsSelected(self, value):
        if self._isSelected != value:
            self._isSelected = value
            if self.on_change is not None:
                self.on_change()
    
    def CountHostedElements(self):
        """Count elements hosted on this wall - using comprehensive detection"""
        count = 0
        try:
            wall_solid = None
            
            # Try to get solid geometry
            try:
                opt = Options()
                opt.ComputeReferences = True
                opt.DetailLevel = ViewDetailLevel.Fine
                geo = self.Wall.get_Geometry(opt)
                
                if geo:
                    for g in geo:
                        if isinstance(g, Solid) and g.Volume > 0:
                            wall_solid = g
                            break
            except:
                pass
            
            # Collect all non-type elements
            collector = FilteredElementCollector(doc).WhereElementIsNotElementType()
            
            found_ids = set()
            
            for el in collector:
                if el.Id == self.Wall.Id:
                    continue
                
                el_id_int = el.Id.IntegerValue
                if el_id_int in found_ids:
                    continue
                
                # Method 1: Host-based
                try:
                    if hasattr(el, 'Host') and el.Host is not None and el.Host.Id == self.Wall.Id:
                        found_ids.add(el_id_int)
                        count += 1
                        continue
                except:
                    pass
                
                # Method 2: Face-based
                try:
                    if hasattr(el, 'HostFace') and el.HostFace is not None:
                        host_ref = el.HostFace
                        h_el = doc.GetElement(host_ref.ElementId)
                        if h_el and h_el.Id == self.Wall.Id:
                            found_ids.add(el_id_int)
                            count += 1
                            continue
                except:
                    pass
                
                # Method 3: Dependent elements
                try:
                    if el.Category:
                        cat_name = el.Category.Name
                        if cat_name in ["Doors", "Windows", "Generic Models", "Curtain Wall Mullions"]:
                            dependent_ids = self.Wall.GetDependentElements(None)
                            if el.Id in dependent_ids:
                                found_ids.add(el_id_int)
                                count += 1
                                continue
                except:
                    pass
                
                # Method 4: Geometry intersection (only if wall has solid)
                if wall_solid and el_id_int not in found_ids:
                    try:
                        el_opt = Options()
                        el_opt.ComputeReferences = True
                        el_opt.DetailLevel = ViewDetailLevel.Fine
                        el_geo = el.get_Geometry(el_opt)
                        
                        if el_geo:
                            for el_g in el_geo:
                                if isinstance(el_g, Solid) and el_g.Volume > 0:
                                    result = BooleanOperationsUtils.ExecuteBooleanOperation(
                                        wall_solid,
                                        el_g,
                                        BooleanOperationsType.Intersect
                                    )
                                    if result and result.Volume > 0:
                                        found_ids.add(el_id_int)
                                        count += 1
                                        break
                    except:
                        pass
        
        except:
            pass
        
        return count


# ==============================================================================
# MAIN WINDOW CLASS
# ==============================================================================

class AssemblyCreationWindow(Window):
    def __init__(self, xaml_path, script_dir):
        # Load XAML
        stream = StreamReader(xaml_path)
        self._window = XamlReader.Load(stream.BaseStream)
        stream.Close()
        
        self.script_dir = script_dir
        self.comment_groups = {}
        self.current_walls = []
        self.selected_comment = None
        self._groups_dirty = True
        
        # Get controls
        self.imgLogo = self._window.FindName("imgLogo")
        self.btnClose = self._window.FindName("btnClose")
        self.txtCommentFilter = self._window.FindName("txtCommentFilter")
        self.lstComments = self._window.FindName("lstComments")
        self.btnSelectAllComments = self._window.FindName("btnSelectAllComments")
        self.btnClearComments = self._window.FindName("btnClearComments")
        self.btnLoadWalls = self._window.FindName("btnLoadWalls")
        self.txtSelectedComment = self._window.FindName("txtSelectedComment")
        self.txtWallCount = self._window.FindName("txtWallCount")
        self.txtSelectedWallCount = self._window.FindName("txtSelectedWallCount")
        self.txtSearch = self._window.FindName("txtSearch")
        self.btnSelectAll = self._window.FindName("btnSelectAll")
        self.btnDeselectAll = self._window.FindName("btnDeselectAll")
        self.dgWalls = self._window.FindName("dgWalls")
        self.txtStatus = self._window.FindName("txtStatus")
        self.txtHostedInfo = self._window.FindName("txtHostedInfo")
        self.txtGroupCount = self._window.FindName("txtGroupCount")
        self.txtReadyCount = self._window.FindName("txtReadyCount")
        self.txtEmpty = self._window.FindName("txtEmpty")
        self.btnCreateAssemblies = self._window.FindName("btnCreateAssemblies")
        self.headerDragArea = self._window.FindName("headerDragArea")
        
        # Store original comment list
        self.all_comment_groups = []
        
        # Setup
        self.LoadLogo()
        self.LoadComments()
        self.SetupEventHandlers()
        self.headerDragArea.MouseLeftButtonDown += self.OnHeaderDrag
        self.UpdateGroupSelectionCount()
        self.UpdateSelectionCount()

    def OnHeaderDrag(self, sender, args):
        self._window.DragMove()
    
    def LoadLogo(self):
        """Load BA logo"""
        try:
            import System.Windows.Media.Imaging as Imaging
            
            logo_path = os.path.join(self.script_dir, "BA_logo.png")
            if not os.path.exists(logo_path):
                logo_path = os.path.join(self.script_dir, "icon.png")
            
            if os.path.exists(logo_path):
                bitmap = Imaging.BitmapImage()
                bitmap.BeginInit()
                bitmap.UriSource = System.Uri(logo_path)
                bitmap.CacheOption = Imaging.BitmapCacheOption.OnLoad
                bitmap.EndInit()
                self.imgLogo.Source = bitmap
        except:
            pass
    
    def LoadComments(self):
        """Load all unique wall comments"""
        self.txtStatus.Text = "Loading wall comments..."
        
        # Collect walls by comment
        walls_by_comment = defaultdict(list)
        
        collector = FilteredElementCollector(doc)\
            .OfCategory(BuiltInCategory.OST_Walls)\
            .WhereElementIsNotElementType()
        
        for wall in collector:
            try:
                # Get comment parameter
                comment_param = wall.get_Parameter(BuiltInParameter.ALL_MODEL_INSTANCE_COMMENTS)
                comment = comment_param.AsString() if comment_param else ""
                
                if not comment:
                    comment = "<No Comment>"
                
                walls_by_comment[comment].append(wall)
            except:
                continue
        
        # Store for later use
        self.comment_groups = walls_by_comment
        
        # Create comment group list
        comment_list = []
        for comment, walls in sorted(walls_by_comment.items()):
            item = CommentGroup(comment, len(walls))
            item.on_change = self.UpdateGroupSelectionCount
            comment_list.append(item)
        
        self.all_comment_groups = comment_list
        self.lstComments.ItemsSource = comment_list
        
        self.txtStatus.Text = "Found {} unique comment values".format(len(comment_list))
    
    def UpdateGroupSelectionCount(self):
        count = sum(1 for group in self.all_comment_groups if group.IsSelected)
        self.txtGroupCount.Text = "{} groups | {} selected".format(len(self.all_comment_groups),count)
        self.btnLoadWalls.IsEnabled = count>0
        self._groups_dirty = True
        self.UpdateSelectionCount()

    def RefreshCommentList(self):
        """Refresh comment list based on filter"""
        filter_text = self.txtCommentFilter.Text.lower() if self.txtCommentFilter.Text else ""
        
        if filter_text:
            filtered = [c for c in self.all_comment_groups 
                       if filter_text in c.Comment.lower()]
        else:
            filtered = self.all_comment_groups
        
        self.lstComments.ItemsSource = ObservableCollection[object](filtered)
    
    def LoadWallsForComment(self):
        selected = [group.Comment for group in self.all_comment_groups if group.IsSelected]
        if not selected:
            self.txtStatus.Text = "Choose at least one wall group on the left."
            return
        self.txtStatus.Text = "Loading panels and related elements..."
        self.current_walls = []
        for comment in selected:
            for wall in self.comment_groups.get(comment, []):
                row = WallData(wall)
                row.on_change = self.UpdateSelectionCount
                self.current_walls.append(row)
        self._groups_dirty = False
        self.txtSelectedComment.Text = selected[0] if len(selected)==1 else "{} wall groups loaded".format(len(selected))
        self.txtSelectedComment.ToolTip = "\n".join(selected)
        self.RefreshWallsGrid()
    
    def RefreshWallsGrid(self):
        search = (self.txtSearch.Text or "").lower().strip()
        filtered = [row for row in self.current_walls if not search or
                    search in " ".join((row.WallId,row.Comment,row.WallType,row.Level)).lower()]
        self.dgWalls.ItemsSource = ObservableCollection[object](filtered)
        self.UpdateSelectionCount()
    
    def UpdateSelectionCount(self):
        selected = [row for row in self.current_walls if row.IsSelected and row.CanCreate]
        visible = list(self.dgWalls.ItemsSource) if self.dgWalls.ItemsSource else []
        hidden = sum(1 for row in selected if row not in visible)
        ready = sum(1 for row in self.current_walls if row.CanCreate)
        self.txtSelectedWallCount.Text = "{} selected".format(len(selected))
        self.txtWallCount.Text = "{} panels loaded | {} shown".format(len(self.current_walls),len(visible))
        self.txtReadyCount.Text = "{} ready | {} already assembled".format(ready,len(self.current_walls)-ready) if self.current_walls else ""
        self.btnCreateAssemblies.IsEnabled = bool(selected) and not self._groups_dirty
        self.btnCreateAssemblies.Content = "CREATE {} ASSEMBL{}".format(len(selected),"Y" if len(selected)==1 else "IES") if selected else "CREATE ASSEMBLY"
        from System.Windows import Visibility
        self.txtEmpty.Visibility = Visibility.Collapsed if visible else Visibility.Visible
        if self.current_walls and not visible:
            self.txtEmpty.Text = "No panels match your search.\nClear the search to see the loaded panels."
        else:
            self.txtEmpty.Text = "Your panels will appear here.\nChoose wall groups and click Load panels to begin."
        if self._groups_dirty:
            self.txtStatus.Text = "Groups changed. Click Load panels to refresh." if self.current_walls else "Choose wall groups, then click Load panels."
        elif selected:
            self.txtStatus.Text = "{} panel(s) selected. Ready to create.".format(len(selected))
        elif self.current_walls:
            self.txtStatus.Text = "Select the panels you want to create. Already assembled panels are unavailable."
        self.txtHostedInfo.Text = "{} selected panel(s) are hidden by your search and will be included.".format(hidden) if hidden else "Related elements and erection-mark orientation are handled automatically. One Undo reverts the batch."
    
    def get_solid(self, element):
        """Get solid geometry from element"""
        try:
            opt = Options()
            opt.ComputeReferences = True
            opt.DetailLevel = ViewDetailLevel.Fine
            geo = element.get_Geometry(opt)
            
            if geo:
                for g in geo:
                    if isinstance(g, Solid) and g.Volume > 0:
                        return g
        except:
            pass
        return None
    
    def GetHostedElements(self, wall):
        """Get all hosted and related elements for a wall - comprehensive method"""
        related = []
        related_ids = set()
        
        try:
            wall_solid = self.get_solid(wall)
            
            # Collect all non-type elements
            collector = FilteredElementCollector(doc).WhereElementIsNotElementType()
            
            for el in collector:
                if el.Id == wall.Id:
                    continue
                
                # Skip if already found
                if el.Id.IntegerValue in related_ids:
                    continue
                
                # -----------------------------
                # 1️⃣ Host-based families (doors, windows, hosted fittings)
                # -----------------------------
                try:
                    if hasattr(el, 'Host') and el.Host is not None and el.Host.Id == wall.Id:
                        related.append(el.Id)
                        related_ids.add(el.Id.IntegerValue)
                        continue
                except:
                    pass
                
                # -----------------------------
                # 2️⃣ Face-based families
                # -----------------------------
                try:
                    if hasattr(el, 'HostFace') and el.HostFace is not None:
                        host_ref = el.HostFace
                        h_el = doc.GetElement(host_ref.ElementId)
                        if h_el and h_el.Id == wall.Id:
                            related.append(el.Id)
                            related_ids.add(el.Id.IntegerValue)
                            continue
                except:
                    pass
                
                # -----------------------------
                # 3️⃣ Elements cutting the wall
                # -----------------------------
                try:
                    cutters = wall.GetDependentElements(ElementCategoryFilter(BuiltInCategory.OST_GenericModel))
                    if cutters and el.Id in cutters:
                        related.append(el.Id)
                        related_ids.add(el.Id.IntegerValue)
                        continue
                except:
                    pass
                
                # -----------------------------
                # 4️⃣ Geometry intersection (if wall has solid)
                # -----------------------------
                if wall_solid:
                    try:
                        el_solid = self.get_solid(el)
                        if el_solid:
                            result = BooleanOperationsUtils.ExecuteBooleanOperation(
                                wall_solid,
                                el_solid,
                                BooleanOperationsType.Intersect
                            )
                            if result and result.Volume > 0:
                                related.append(el.Id)
                                related_ids.add(el.Id.IntegerValue)
                    except:
                        pass
        
        except Exception as e:
            output.print_md("Warning: Error finding hosted elements - {}".format(str(e)))
        
        return related
    
    def CreateAssemblies(self):
        from System.Windows.Controls import DataGridEditingUnit
        self.dgWalls.CommitEdit(DataGridEditingUnit.Cell, True)
        self.dgWalls.CommitEdit(DataGridEditingUnit.Row, True)
        selected = [row for row in self.current_walls if row.IsSelected and row.CanCreate]
        if not selected:
            TaskDialog.Show("Create Assembly", "Select walls to create assemblies.")
            return
        message = ("Create {} assembly(s), name them from wall Comments, and automatically align their origins?\n\n"
                   "Related elements are included and each assembly is oriented automatically using its erection mark.\n"
                   "Panels without a usable erection mark are created with their current origin and reported.").format(len(selected))
        if TaskDialog.Show("Create Assembly", message, TaskDialogCommonButtons.Yes | TaskDialogCommonButtons.No) != TaskDialogResult.Yes:
            return
        self._window.Close()
        results = assembly_align.create_and_align(doc, [(row.Wall,row.Comment) for row in selected], self.GetHostedElements)
        created = [row for row in results if row['created']]
        aligned = [row for row in created if row['status'] in ('Aligned','Already aligned')]
        missing = len(created)-len(aligned)
        failed = len([row for row in results if not row['created'] and not row.get('skipped')])
        skipped = len([row for row in results if row.get('skipped')])
        output.print_md("# Create Assembly")
        for row in results:
            message = "Wall {} | {}".format(row['wall'],row['status'])
            if row['created']:
                message += " | {} | Assembly {}".format(row['name'],row['assembly'])
                if row['angle'] is not None:
                    message += " | rotation {:.2f} degrees".format(row['angle'])
                if row['excluded_members']:
                    message += " | {} hosted elements could not be added".format(row['excluded_members'])
            output.print_md(message)
        TaskDialog.Show("Create Assembly", "Created: {}\nOrientation set: {}\nNo mark / direction: {}\nAlready assembled: {}\nFailed: {}\n\nSee the output report for details. Both steps use one Undo entry.".format(
            len(created),len(aligned),missing,skipped,failed))
    
    # EVENT HANDLERS
    def SetupEventHandlers(self):
        """Setup all event handlers"""
        self.btnClose.Click += self.OnClose
        self.txtCommentFilter.TextChanged += self.OnCommentFilterChanged
        self.btnSelectAllComments.Click += self.OnSelectAllComments
        self.btnClearComments.Click += self.OnClearComments
        self.btnLoadWalls.Click += self.OnLoadWalls
        self.txtSearch.TextChanged += self.OnSearchChanged
        self.btnSelectAll.Click += self.OnSelectAll
        self.btnDeselectAll.Click += self.OnDeselectAll
        self.btnCreateAssemblies.Click += self.OnCreateAssemblies
        self.dgWalls.CellEditEnding += self.OnCellEditEnding
    
    def OnCellEditEnding(self, sender, args):
        """Update selection count when checkbox is edited"""
        # Use dispatcher to update after edit completes
        self._window.Dispatcher.BeginInvoke(
            System.Windows.Threading.DispatcherPriority.Background,
            System.Action(self.UpdateSelectionCount)
        )
    
    def OnClose(self, sender, args):
        """Close window"""
        self._window.Close()
    
    def OnCommentFilterChanged(self, sender, args):
        """Filter comment list"""
        self.RefreshCommentList()
    
    def OnSelectAllComments(self, sender, args):
        """Select all visible comments"""
        if self.lstComments.ItemsSource:
            for item in self.lstComments.ItemsSource:
                item.IsSelected = True
            self.lstComments.Items.Refresh()
    
    def OnClearComments(self, sender, args):
        for group in self.all_comment_groups:
            group.IsSelected = False
        self.lstComments.Items.Refresh()
        self.UpdateGroupSelectionCount()
    
    def OnLoadWalls(self, sender, args):
        """Load walls for selected comment"""
        self.LoadWallsForComment()
    
    def OnSearchChanged(self, sender, args):
        """Search text changed"""
        self.RefreshWallsGrid()
    
    def OnSelectAll(self, sender, args):
        if self.dgWalls.ItemsSource:
            for row in self.dgWalls.ItemsSource:
                if row.CanCreate:
                    row.IsSelected = True
            self.dgWalls.Items.Refresh()
        self.UpdateSelectionCount()
    
    def OnDeselectAll(self, sender, args):
        for row in self.current_walls:
            row.IsSelected = False
        self.dgWalls.Items.Refresh()
        self.UpdateSelectionCount()
    
    def OnCreateAssemblies(self, sender, args):
        """Create assemblies button clicked"""
        self.CreateAssemblies()
    
    def ShowDialog(self):
        """Show the window"""
        return self._window.ShowDialog()


# ==============================================================================
# MAIN
# ==============================================================================

def main():
    script_dir = os.path.dirname(__file__)
    xaml_path = os.path.join(script_dir, 'AssemblyCreation.xaml')
    try:
        window = AssemblyCreationWindow(xaml_path, script_dir)
        window.ShowDialog()
    except Exception as error:
        forms.alert(str(error), title='Create Assembly')


if __name__ == '__main__':
    main()
