"""Preview and replace text in assembly and view names in the active project."""
import os
import clr
clr.AddReference('PresentationFramework')
clr.AddReference('PresentationCore')
clr.AddReference('System.Data')
from System.Data import DataTable
from System import Boolean, Int64, String
from System.IO import File
from System.Windows.Markup import XamlReader
from System.Windows.Interop import WindowInteropHelper
from System.Windows.Controls import DataGridEditingUnit
from pyrevit import revit, forms
import rename_engine


class FindReplaceWindow(object):
    def __init__(self):
        self.doc = revit.doc
        self.rows = []
        self.loading = False
        self.signature = None
        stream = File.OpenRead(os.path.join(os.path.dirname(__file__),'FindReplace.xaml'))
        try:
            self.window = XamlReader.Load(stream)
        finally:
            stream.Dispose()
        WindowInteropHelper(self.window).Owner = revit.uidoc.Application.MainWindowHandle
        self.table = DataTable('Names')
        for name,type_ in [('Use',Boolean),('Kind',String),('Id',Int64),('Old',String),('New',String),('Status',String)]:
            self.table.Columns.Add(name,type_)
        self.control('results').ItemsSource = self.table.DefaultView
        self.control('drag').MouseLeftButtonDown += self.on_drag
        self.control('close').Click += self.on_close
        self.control('preview').Click += self.on_preview
        self.control('apply').Click += self.on_apply
        self.control('selectAll').Click += self.on_all
        self.control('selectNone').Click += self.on_none
        for name in ('find','replacement'):
            self.control(name).TextChanged += self.on_inputs
        for name in ('assemblies','views','templates','matchCase'):
            self.control(name).Click += self.on_inputs
        self.table.ColumnChanged += self.on_row

    def control(self,name):
        return self.window.FindName(name)

    def options(self):
        return ([line.strip() for line in self.control('find').Text.splitlines() if line.strip()],
                self.control('replacement').Text,
                bool(self.control('assemblies').IsChecked), bool(self.control('views').IsChecked),
                bool(self.control('templates').IsChecked), bool(self.control('matchCase').IsChecked))

    def on_inputs(self,sender,event):
        self.control('apply').IsEnabled = False
        self.control('status').Text = 'Settings changed. Click FIND / PREVIEW to refresh.'

    def on_drag(self,sender,event):
        self.window.DragMove()

    def on_close(self,sender,event):
        self.window.Close()

    def on_preview(self,sender,event):
        try:
            options = self.options()
            self.rows = rename_engine.build_plan(self.doc,*options)
            self.signature = options
            self.loading = True
            try:
                self.table.Rows.Clear()
                for row in self.rows:
                    self.table.Rows.Add(row['use'],row['kind'],row['id'],row['old'],row['new'],row['status'])
            finally:
                self.loading = False
            self.refresh()
        except Exception as error:
            self.control('apply').IsEnabled = False
            self.control('status').Text = str(error)

    def refresh(self):
        for row,data in zip(self.rows,self.table.Rows):
            row['use'] = bool(data['Use'])
        rename_engine.validate(self.rows,rename_engine.inventory(self.doc))
        self.loading = True
        try:
            for row,data in zip(self.rows,self.table.Rows):
                data['Status'] = row['status']
        finally:
            self.loading = False
        ready = sum(1 for r in self.rows if r['use'] and r['status']=='Ready')
        errors = sum(1 for r in self.rows if r['use'] and r['status']!='Ready')
        self.control('status').Text = '{} found / {} selected and ready / {} conflicts or errors'.format(len(self.rows),ready,errors)
        self.control('apply').IsEnabled = ready>0 and errors==0 and self.signature==self.options()

    def on_row(self,sender,event):
        if not self.loading and event.Column.ColumnName=='Use':
            self.refresh()

    def select(self,value):
        self.loading = True
        try:
            for row in self.table.Rows:
                row['Use'] = value
        finally:
            self.loading = False
        self.refresh()

    def on_all(self,sender,event):
        self.select(True)

    def on_none(self,sender,event):
        self.select(False)

    def on_apply(self,sender,event):
        try:
            grid = self.control('results')
            grid.CommitEdit(DataGridEditingUnit.Cell,True)
            grid.CommitEdit(DataGridEditingUnit.Row,True)
            self.refresh()
            if not self.control('apply').IsEnabled:
                return
            count = sum(1 for row in self.rows if row['use'])
            if not forms.alert('Replace {} selected name(s) in the active project?\n\nReview the Old Name and New Name columns before confirming.'.format(count),
                               title='Confirm Find and Replace',yes=True,no=True):
                return
            count = rename_engine.apply(self.doc,self.rows)
            self.on_preview(None,None)
            self.control('status').Text = '{} name(s) replaced. Use Revit Undo to undo this batch.'.format(count)
        except Exception as error:
            self.control('status').Text = 'No changes kept: {}'.format(error)
            self.control('apply').IsEnabled = False


def main():
    try:
        FindReplaceWindow().window.ShowDialog()
    except Exception as error:
        forms.alert(str(error),title='Find and Replace')


if __name__ == '__main__':
    main()
