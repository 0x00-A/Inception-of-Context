"""A small class to exercise class and method chunking."""


class Users:
    def __init__(self):
        self.names = []

    def add(self, name):
        if name not in self.names:
            self.names.append(name)

    def contains(self, name):
        return name in self.names

    def remove(self, name):
        self.names.remove(name)
