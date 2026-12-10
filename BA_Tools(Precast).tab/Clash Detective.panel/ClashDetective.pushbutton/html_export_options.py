import os
import clr
clr.AddReference('WindowsBase')
clr.AddReference('PresentationFramework')
clr.AddReference('System.Xaml')
from System.IO import File
from System.Windows.Markup import XamlReader


class HtmlExportOptions(object):
    def __init__(self, owner, selected_count, filtered_count, all_count):
        stream = File.OpenRead(os.path.join(os.path.dirname(__file__),'HtmlExport.xaml'))
        try:
            self.window = XamlReader.Load(stream)
        finally:
            stream.Dispose()
        self.window.Owner = owner
        for name,label,count in (('selected','Selected clashes',selected_count),('filtered','Current filtered list',filtered_count),('all','All test clashes (all statuses)',all_count)):
            control = self.window.FindName(name)
            control.Content = '{} ({})'.format(label,count)
            control.IsEnabled = count>0
        if not filtered_count:
            self.window.FindName('all').IsChecked = True
        self.window.FindName('cancel').Click += self.cancel
        self.window.FindName('export').Click += self.accept
        self.window.FindName('snapshots').Click += self.toggle_images

    def toggle_images(self,sender,event):
        self.window.FindName('saved').IsEnabled = bool(self.window.FindName('snapshots').IsChecked)

    def cancel(self,sender,event):
        self.window.DialogResult = False

    def accept(self,sender,event):
        self.window.DialogResult = True

    def show(self):
        if not self.window.ShowDialog():
            return None
        scope = next(name for name in ('selected','filtered','all') if self.window.FindName(name).IsChecked)
        return {'scope':scope,'snapshots':bool(self.window.FindName('snapshots').IsChecked),
                'saved':bool(self.window.FindName('saved').IsChecked)}
